"""
load_warehouse.py

Reads the messy src_* tables, validates them, links each person's records
across the different source systems into ONE trusted master record, and
loads the clean dim_/fact_ warehouse tables. This is the
governance-enforcement + master data management step: messy data never
reaches the dashboards directly, only what passes through here does.

Every run is tracked:
  - etl_run           one row per load, with its counts (status 'failed' if it errors)
  - dq_issue          every rule a source row broke (rejected rows never reach the warehouse)
  - mdm_match_review  every link the matcher would not make on its own
  - lineage columns   each master/fact row records the source row it came from
                      and how it was matched (match_method, match_score)

Record linking -- no two systems share a person ID, so:
  - Finance -> exams: EXACT, via deterministic ID transformation
    ('REG-2021-0034' -> '2021/0034'); a payment whose name disagrees with
    the student's is still loaded but flagged.
  - Admissions -> exams and Research -> HR: by name, but only ever among
    candidates that agree on hard facts (department + date of birth for
    students, department for staff). A link is made automatically only when
    exactly one candidate is a confident name match (see decide()); namesakes
    -- two "Treasure Okafor"s in one department -- are never guessed between,
    they go to the Match Review queue for a person to resolve. A student is
    linked to at most one admission record and vice versa.
  - Decisions made in Match Review (mdm_match_decision) are applied first on
    every run, so a person's ruling is never overridden by the matcher.

When systems disagree about the same person, one system is the authority
for each fact (survivorship), and every disagreement is recorded:
  - name, gender, date of birth: Registry (src_admissions) once linked;
    otherwise the spelling the exams office used most often, tidied up
  - department, results: Exams;  payments: Bursary;  staff details: HR
  - checked: names re-typed differently across systems, dates of birth that
    differ between Exams and Registry, emails shared by two applicants,
    salaries outside the rank's pay band, possible duplicate HR records.
"""

import difflib
import json
import sys
from collections import Counter, defaultdict

import pandas as pd
from sqlalchemy import MetaData, Table, create_engine, insert, text

from db import admin_url

FACULTIES = [
    ("Faculty of Computing and Information Technology", [
        "Computer Science", "Information Technology", "Software Engineering", "Cybersecurity",
    ]),
    ("Faculty of Management and Social Sciences", [
        "Accounting", "Business Administration", "Economics", "Mass Communication", "Political Science",
    ]),
    ("Faculty of Science", [
        "Biochemistry", "Microbiology", "Physics",
    ]),
    ("Faculty of Arts and Humanities", [
        "English Language", "History and International Studies",
    ]),
]
# Must stay identical to the DEPARTMENTS list in generate_synthetic_data.py --
# course codes and department fields in the source tables were generated
# using this exact set, so PREFIX_TO_DEPT below only works if it matches.
DEPARTMENTS = [dept for _, depts in FACULTIES for dept in depts]
DEPARTMENT_TO_FACULTY = {dept: faculty for faculty, depts in FACULTIES for dept in depts}
PREFIX_TO_DEPT = {d[:3].upper(): d for d in DEPARTMENTS}

AUTO_MATCH = 0.85   # name similarity needed to link without a person checking...
MIN_MARGIN = 0.10   # ...and this far ahead of the next-best candidate
REVIEW_MIN = 0.60   # weaker candidates aren't worth showing a reviewer

# Monthly pay band per rank (HR's grading structure); keep in step with the generator.
SALARY_BANDS = {
    "Assistant Lecturer": (180000, 260000),
    "Lecturer II": (240000, 340000),
    "Lecturer I": (320000, 430000),
    "Senior Lecturer": (410000, 540000),
    "Professor": (520000, 650000),
}
KEEP_ISSUE_RUNS = 20   # dq_issue history kept per load (older runs' rows are pruned)

MATRIC_RE = r"^\d{4}/\d{4,}$"
REG_RE = r"^REG-\d{4}-\d{4,}$"
SESSION_RE = r"^\d{4}/\d{4}$"


def normalize(name: str) -> str:
    return " ".join(str(name).strip().lower().split())


def tidy_name(name: str) -> str:
    """'  aMINA   balogun ' -> 'Amina Balogun' (for names no authority confirmed)."""
    return " ".join(w.capitalize() for w in str(name).split())


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def reg_number_to_matric(reg_number: str) -> str:
    """'REG-2021-0034' -> '2021/0034'."""
    _, year, seq = reg_number.split("-")
    return f"{year}/{seq}"


def decide(name: str, candidates: list[tuple]) -> tuple[str, object, float | None, list[tuple]]:
    """Decide one record against its candidates [(key, name, context), ...].

    Returns (outcome, key, score, ranked): outcome is 'auto' (key is the
    match), 'review' (plausible candidates but none clearly the one) or
    'unmatched' (no plausible candidate). ranked is [(score, key, name, context)].
    """
    ranked = sorted(
        ((round(similarity(name, cand_name), 3), key, cand_name, ctx)
         for key, cand_name, ctx in candidates),
        key=lambda r: -r[0],
    )
    ranked = [r for r in ranked if r[0] >= REVIEW_MIN]
    if not ranked:
        return "unmatched", None, None, []
    best = ranked[0][0]
    runner_up = ranked[1][0] if len(ranked) > 1 else 0.0
    if best >= AUTO_MATCH and best - runner_up >= MIN_MARGIN:
        return "auto", ranked[0][1], best, ranked
    return "review", None, best, ranked


def review_item(entity, source_table, source_key, source_name, source_context, ranked, reason):
    return {
        "entity": entity,
        "source_table": source_table,
        "source_key": str(source_key),
        "source_name": source_name,
        "source_context": source_context,
        "candidates": [{"key": str(k), "name": n, "context": c, "score": s} for s, k, n, c in ranked[:5]],
        "reason": reason,
    }


def match_students(students: pd.DataFrame, admissions: pd.DataFrame, decisions: dict):
    """Link each exam-office student to at most one admission record.

    students:   matric_no, student_name, department, date_of_birth, admission_year
    admissions: admission_id, applicant_name, department, date_of_birth, admission_year
    decisions:  {matric_no: admission_id or None} from Match Review

    Returns ({matric_no: (method, admission_id or None, score)}, [review items]).
    """
    claimed = {aid for aid in decisions.values() if aid is not None}
    by_dob, by_year = defaultdict(list), defaultdict(list)
    for a in admissions.itertuples(index=False):
        if a.admission_id in claimed:
            continue
        ctx = f"Admission #{a.admission_id} · {a.admission_year} intake · DOB {a.date_of_birth} · {a.gender}"
        by_dob[(a.department, a.date_of_birth)].append((a.admission_id, a.applicant_name, ctx))
        by_year[(a.department, a.admission_year)].append((a.admission_id, a.applicant_name, ctx))

    links, ranked_by_matric = {}, {}
    for s in students.itertuples(index=False):
        if s.matric_no in decisions:
            links[s.matric_no] = ("steward", decisions[s.matric_no], None)
            continue
        # Same department and date of birth first; only if nobody there is
        # plausible (e.g. the DOB was mis-keyed) widen to the same intake year.
        same_year = by_year.get((s.department, s.admission_year), [])
        outcome, aid, score, ranked = decide(s.student_name, by_dob.get((s.department, s.date_of_birth), []))
        if outcome == "unmatched":
            outcome, aid, score, ranked = decide(s.student_name, same_year)
        elif outcome == "review":
            # The DOB itself may be the typo: show the reviewer that intake
            # year's plausible applicants too, so the right one is on the list.
            seen = {r[1] for r in ranked}
            ranked += [r for r in decide(s.student_name, same_year)[3] if r[1] not in seen]
        links[s.matric_no] = (outcome, aid, score)
        ranked_by_matric[s.matric_no] = ranked

    # One admission, one student: if two records both claim the same
    # admission, neither gets it automatically.
    claims = Counter(aid for method, aid, _ in links.values() if method == "auto")
    contested = {aid for aid, n in claims.items() if n > 1}

    reviews = []
    for s in students.itertuples(index=False):
        method, aid, score = links[s.matric_no]
        if method == "auto" and aid in contested:
            links[s.matric_no] = ("review", None, score)
            reason = "Another student record is an equally good match for the same admission record"
        elif method == "review":
            reason = ("Several applicants share this name in the same department"
                      if len(ranked_by_matric[s.matric_no]) > 1
                      else "Closest admission record's name is too different to link automatically")
        else:
            continue
        reviews.append(review_item(
            "student", "src_examinations", s.matric_no, s.student_name,
            f"Matric {s.matric_no} · {s.department} · DOB {s.date_of_birth}",
            ranked_by_matric[s.matric_no], reason,
        ))
    return links, reviews


def match_research(research: pd.DataFrame, hr: pd.DataFrame, decisions: dict):
    """Attribute each research output to one HR staff record.

    research: research_id, staff_name, department (may be None)
    hr:       staff_record_id, staff_name, department, designation
    decisions: {research_id (str): staff_record_id or None}

    Returns ({research_id: (method, staff_record_id or None, score)}, [review items]).
    """
    by_dept, everyone = defaultdict(list), []
    for h in hr.itertuples(index=False):
        cand = (h.staff_record_id, h.staff_name,
                f"Staff #{h.staff_record_id} · {h.department} · {h.designation}")
        by_dept[h.department].append(cand)
        everyone.append(cand)

    links, reviews = {}, []
    for r in research.itertuples(index=False):
        if str(r.research_id) in decisions:
            links[r.research_id] = ("steward", decisions[str(r.research_id)], None)
            continue
        outcome, sid, score, ranked = decide(r.staff_name, by_dept[r.department] if r.department else everyone)
        links[r.research_id] = (outcome, sid, score)
        if outcome == "review":
            reviews.append(review_item(
                "staff", "src_research", r.research_id, r.staff_name,
                f"Research #{r.research_id} · {r.department or 'department not recorded'}",
                ranked,
                "Several staff share this name" + (" in the same department" if r.department else ""),
            ))
    return links, reviews


def bulk_insert(conn, table_name: str, rows: list[dict]) -> None:
    """One batched multi-row INSERT per table (the original issued one INSERT
    statement per row: ~100,000 round trips per load)."""
    if rows:
        conn.execute(insert(Table(table_name, MetaData(), autoload_with=conn)), rows)


def mode(series: pd.Series):
    """Most common non-empty value (exam rows re-type the name per row)."""
    counts = series.value_counts()
    return counts.idxmax() if len(counts) else None


def load(conn, run_id: int) -> dict:
    read = lambda sql: pd.read_sql(text(sql), conn)
    admissions = read("SELECT * FROM src_admissions ORDER BY admission_id")
    exams = read("SELECT * FROM src_examinations ORDER BY exam_record_id")
    finance = read("SELECT * FROM src_finance ORDER BY payment_id")
    hr = read("SELECT * FROM src_hr_staff ORDER BY staff_record_id")
    research = read("SELECT * FROM src_research ORDER BY research_id")
    decisions = read("SELECT entity, source_key, target_key FROM mdm_match_decision")

    issues = []

    def flag(frame, mask, dataset, rule, severity, id_col, detail):
        """Record an issue for every row where mask is true; returns the rest."""
        for row in frame[mask].itertuples(index=False):
            issues.append({
                "run_id": run_id, "dataset": dataset, "rule": rule, "severity": severity,
                "record_ref": f"{dataset} #{getattr(row, id_col)}", "detail": detail(row),
            })
        return frame[~mask]

    # ---------- Validate: rejected rows (High) never reach the warehouse ----------
    exams["department"] = exams["course_code"].str[:3].map(PREFIX_TO_DEPT)
    ex = flag(exams, ~exams["matric_no"].fillna("").str.match(MATRIC_RE), "src_examinations",
              "Malformed matric number", "High", "exam_record_id", lambda r: f"matric_no '{r.matric_no}'")
    ex = flag(ex, ~ex["score"].between(0, 100), "src_examinations", "Score outside 0-100", "High",
              "exam_record_id", lambda r: f"{r.matric_no} {r.course_code}: score {r.score}")
    ex = flag(ex, ~ex["session"].fillna("").str.match(SESSION_RE) | ~ex["semester"].isin(["First", "Second"]),
              "src_examinations", "Invalid session or semester", "High", "exam_record_id",
              lambda r: f"session '{r.session}', semester '{r.semester}'")
    ex = flag(ex, ex["department"].isna(), "src_examinations", "Unknown course code", "High",
              "exam_record_id", lambda r: f"course '{r.course_code}'")
    ex = flag(ex, ex.duplicated(["matric_no", "course_code", "session", "semester"]), "src_examinations",
              "Duplicate exam result", "Medium", "exam_record_id",
              lambda r: f"{r.matric_no} {r.course_code} {r.session} {r.semester} entered more than once; first kept")

    fin = flag(finance, ~finance["reg_number"].fillna("").str.match(REG_RE), "src_finance",
               "Malformed registration number", "High", "payment_id", lambda r: f"reg_number '{r.reg_number}'")
    fin = flag(fin, fin["amount_paid"] < 0, "src_finance", "Negative payment amount", "High",
               "payment_id", lambda r: f"{r.reg_number}: ₦{r.amount_paid:,.0f}")
    fin = flag(fin, ~fin["session"].fillna("").str.match(SESSION_RE), "src_finance", "Invalid session",
               "High", "payment_id", lambda r: f"session '{r.session}'")

    hr_ok = flag(hr, ~hr["department"].isin(DEPARTMENTS) | (hr["salary"] < 0), "src_hr_staff",
                 "Unknown department or negative salary", "High", "staff_record_id",
                 lambda r: f"{r.staff_name}: department '{r.department}', salary {r.salary}")
    rs = flag(research, research["funding_amount"] < 0, "src_research", "Negative funding amount",
              "High", "research_id", lambda r: f"{r.staff_name}: {r.funding_amount}")
    unknown_dept = rs["department"].notna() & ~rs["department"].isin(DEPARTMENTS)
    flag(rs, unknown_dept, "src_research", "Unknown department", "Medium", "research_id",
         lambda r: f"'{r.department}' ignored; matched against all staff")
    rs = rs.assign(department=rs["department"].astype(object).where(~unknown_dept & rs["department"].notna(), None))

    # ---------- Consistency checks (rows still load; the issue is recorded) ----------
    email = admissions["email"].str.strip().str.lower()
    flag(admissions, email.notna() & email.duplicated(keep=False), "src_admissions",
         "Email shared by different applicants", "Medium", "admission_id",
         lambda r: f"{r.email} is also on another applicant's record ({r.applicant_name})")
    band = hr_ok["designation"].map(SALARY_BANDS)
    off_band = pd.Series([isinstance(b, tuple) and not (b[0] <= sal <= b[1])
                          for b, sal in zip(band, hr_ok["salary"])], index=hr_ok.index, dtype=bool)
    flag(hr_ok, off_band, "src_hr_staff", "Salary outside rank's pay band", "Medium", "staff_record_id",
         lambda r: (f"{r.staff_name}, {r.designation}: ₦{r.salary:,.0f} "
                    f"(band ₦{SALARY_BANDS[r.designation][0]:,}-₦{SALARY_BANDS[r.designation][1]:,})"))
    hr_person = hr_ok["staff_name"].map(normalize) + "|" + hr_ok["department"] + "|" + hr_ok["gender"].fillna("")
    flag(hr_ok, hr_person.duplicated(keep=False), "src_hr_staff", "Possible duplicate staff record", "Low",
         "staff_record_id", lambda r: (f"{r.staff_name} ({r.department}) appears more than once in HR; "
                                       "kept as separate staff, confirm they are different people"))

    # ---------- One row per student, as the exams office knows them ----------
    students = ex.groupby("matric_no", sort=True).agg(
        student_name=("student_name", mode),
        department=("department", mode),
        date_of_birth=("date_of_birth", mode),
        first_session=("session", "min"),
    ).reset_index()
    students["admission_year"] = students["matric_no"].str[:4].astype(int)

    # ---------- Link students to admission records ----------
    student_decisions = {
        r.source_key: (int(r.target_key) if r.target_key is not None else None)
        for r in decisions[decisions["entity"] == "student"].itertuples(index=False)
    }
    student_links, reviews = match_students(students, admissions, student_decisions)

    adm_by_id = admissions.set_index("admission_id")
    reg_by_matric = {}
    for reg in fin["reg_number"]:
        reg_by_matric.setdefault(reg_number_to_matric(reg), reg)

    # ---------- Rebuild the warehouse in this transaction ----------
    conn.execute(text("""
        TRUNCATE fact_research_output, fact_staffing, fact_finance, fact_exam_results,
                 fact_enrolment, dim_staff_master, dim_student_master, dim_department
        RESTART IDENTITY CASCADE
    """))
    bulk_insert(conn, "dim_department", [
        {"department_name": d, "faculty": DEPARTMENT_TO_FACULTY[d]} for d in DEPARTMENTS])
    dept_key = dict(conn.execute(text("SELECT department_name, department_key FROM dim_department")).all())

    student_rows, method_counts = [], Counter()
    for s in students.itertuples(index=False):
        method, aid, score = student_links[s.matric_no]
        method = {"auto": "auto", "steward": "steward", "review": "pending_review"}.get(method, "unmatched")
        if aid is not None and aid not in adm_by_id.index:   # a decision pointing at a vanished record
            issues.append({"run_id": run_id, "dataset": "mdm_match_decision", "rule": "Decision points at a missing record",
                           "severity": "Medium", "record_ref": f"student {s.matric_no}",
                           "detail": f"admission #{aid} no longer exists; treated as unmatched"})
            method, aid = "unmatched", None
        adm = adm_by_id.loc[aid] if aid is not None else None
        method_counts[method] = method_counts[method] + 1
        student_rows.append({
            "matric_no": s.matric_no,
            # Registry is the naming authority once a student is linked to their admission
            "full_name": " ".join(adm["applicant_name"].split()) if adm is not None else tidy_name(s.student_name),
            "department_key": dept_key[s.department],
            "admission_year": int(adm["admission_year"]) if adm is not None else s.admission_year,
            "gender": adm["gender"] if adm is not None else None,
            "date_of_birth": adm["date_of_birth"] if adm is not None else s.date_of_birth,
            "source_admission_id": int(aid) if aid is not None else None,
            "source_matric_no": s.matric_no,
            "source_reg_number": reg_by_matric.get(s.matric_no),
            "match_method": method,
            "match_score": score,
        })
        if method in ("pending_review", "unmatched"):
            issues.append({"run_id": run_id, "dataset": "dim_student_master",
                           "rule": "Student awaiting match review" if method == "pending_review"
                                   else "Student with no admission record",
                           "severity": "Medium", "record_ref": f"student {s.matric_no}",
                           "detail": f"{s.student_name}, {s.department}"})
    bulk_insert(conn, "dim_student_master", student_rows)

    # Disagreements between systems about a linked student. The master record
    # already holds Registry's value; these say where the other system differs.
    master = pd.DataFrame(student_rows).set_index("matric_no")
    linked = master["source_admission_id"].notna()
    exam_dob = students.set_index("matric_no")["date_of_birth"]
    dob_clash = linked & (pd.to_datetime(exam_dob.reindex(master.index)) != pd.to_datetime(master["date_of_birth"]))
    for matric in master.index[dob_clash]:
        issues.append({"run_id": run_id, "dataset": "src_examinations",
                       "rule": "Date of birth differs from Registry", "severity": "Medium",
                       "record_ref": f"student {matric}",
                       "detail": f"Exams has {exam_dob[matric]}, Registry has {master.at[matric, 'date_of_birth']}; "
                                 "Registry's date is used"})
    spellings = ex.groupby("matric_no")["student_name"].agg(lambda v: sorted({" ".join(n.split()) for n in v}))
    for matric, names in spellings.items():
        kept = master.at[matric, "full_name"]
        others = [n for n in names if n != kept]
        if others:
            issues.append({"run_id": run_id, "dataset": "src_examinations",
                           "rule": "Name spelled differently across systems", "severity": "Low",
                           "record_ref": f"student {matric}",
                           "detail": f"Exams also has {', '.join(repr(n) for n in others)}; "
                                     f"master record uses {kept!r}"
                                     + (" (Registry)" if linked[matric] else "")})
    student_key = dict(conn.execute(text("SELECT matric_no, student_key FROM dim_student_master")).all())
    name_by_matric = {r["matric_no"]: r["full_name"] for r in student_rows}

    linked_admissions = {r["source_admission_id"] for r in student_rows if r["source_admission_id"] is not None}
    flag(admissions, ~admissions["admission_id"].isin(linked_admissions), "src_admissions",
         "Admission not linked to any student", "Low", "admission_id",
         lambda r: f"{r.applicant_name}, {r.department}, {r.admission_year} intake")

    bulk_insert(conn, "fact_enrolment", [{
        "student_key": student_key[r["matric_no"]],
        "department_key": r["department_key"],
        "session": f"{r['admission_year']}/{r['admission_year'] + 1}",
        "status": "Active" if r["match_method"] in ("auto", "steward") and r["source_admission_id"] else "Unverified",
    } for r in student_rows])

    bulk_insert(conn, "fact_exam_results", [{
        "student_key": student_key[r.matric_no], "course_code": r.course_code, "score": r.score,
        "session": r.session, "semester": r.semester, "source_exam_record_id": r.exam_record_id,
    } for r in ex.itertuples(index=False)])

    fin["matric_no"] = fin["reg_number"].map(reg_number_to_matric)
    fin = flag(fin, ~fin["matric_no"].isin(student_key.keys()), "src_finance", "Payment for unknown student",
               "High", "payment_id", lambda r: f"{r.reg_number} has no matching matric number")
    conflict = [similarity(r.student_name, name_by_matric[r.matric_no]) < REVIEW_MIN
                for r in fin.itertuples(index=False)]
    flag(fin, pd.Series(conflict, index=fin.index, dtype=bool), "src_finance", "Payer name differs from student",
         "Medium", "payment_id",
         lambda r: f"bursary has '{r.student_name}', student record is '{name_by_matric[r.matric_no]}'")
    bulk_insert(conn, "fact_finance", [{
        "student_key": student_key[r.matric_no], "amount_paid": r.amount_paid, "fee_type": r.fee_type,
        "session": r.session, "source_payment_id": r.payment_id,
    } for r in fin.itertuples(index=False)])

    # ---------- Staff: HR is the canonical source, one master per HR record ----------
    bulk_insert(conn, "dim_staff_master", [{
        "staff_no": f"STAFF-{r.staff_record_id:04d}",   # stable: tied to the HR record, not load order
        "full_name": r.staff_name, "department_key": dept_key[r.department],
        "designation": r.designation, "gender": r.gender, "source_staff_record_id": r.staff_record_id,
    } for r in hr_ok.itertuples(index=False)])
    staff_key = dict(conn.execute(text("SELECT source_staff_record_id, staff_key FROM dim_staff_master")).all())
    bulk_insert(conn, "fact_staffing", [{
        "staff_key": staff_key[r.staff_record_id], "department_key": dept_key[r.department],
        "salary": r.salary, "date_employed": r.date_employed,
    } for r in hr_ok.itertuples(index=False)])

    staff_decisions = {
        r.source_key: (int(r.target_key) if r.target_key is not None else None)
        for r in decisions[decisions["entity"] == "staff"].itertuples(index=False)
    }
    research_links, staff_reviews = match_research(rs, hr_ok, staff_decisions)
    reviews += staff_reviews
    research_rows, research_counts = [], Counter()
    for r in rs.itertuples(index=False):
        method, sid, score = research_links[r.research_id]
        if sid is not None and sid not in staff_key:
            method, sid = "unmatched", None
        research_counts["steward_rejected" if method == "steward" and sid is None else method] += 1
        if sid is None:
            if method != "review":
                issues.append({"run_id": run_id, "dataset": "src_research",
                               "rule": "Research output not attributable to staff", "severity": "Medium",
                               "record_ref": f"src_research #{r.research_id}",
                               "detail": f"'{r.staff_name}' matches no HR record; not loaded"})
            continue
        research_rows.append({
            "staff_key": staff_key[sid], "title": r.title, "year": r.year,
            "funding_amount": r.funding_amount, "source_research_id": r.research_id,
            "match_method": method, "match_score": score,
        })
    bulk_insert(conn, "fact_research_output", research_rows)

    # ---------- Review queue + issues ----------
    conn.execute(text("DELETE FROM mdm_match_review"))
    for item in reviews:
        item["run_id"] = run_id
        item["candidates"] = json.dumps(item["candidates"])
    if reviews:
        conn.execute(text("""
            INSERT INTO mdm_match_review
                (run_id, entity, source_table, source_key, source_name, source_context, candidates, reason)
            VALUES (:run_id, :entity, :source_table, :source_key, :source_name, :source_context,
                    CAST(:candidates AS JSONB), :reason)
        """), reviews)
    bulk_insert(conn, "dq_issue", issues)
    conn.execute(text("DELETE FROM dq_issue WHERE run_id <= :old"), {"old": run_id - KEEP_ISSUE_RUNS})

    return {
        "rows_read": {"src_admissions": len(admissions), "src_examinations": len(exams),
                      "src_finance": len(finance), "src_hr_staff": len(hr), "src_research": len(research)},
        "rows_loaded": {"dim_student_master": len(student_rows), "fact_exam_results": len(ex),
                        "fact_finance": len(fin), "dim_staff_master": len(hr_ok),
                        "fact_research_output": len(research_rows)},
        "students_by_match": dict(method_counts),
        "research_by_match": dict(research_counts),
        "review_queue": {"student": sum(1 for r in reviews if r["entity"] == "student"),
                         "staff": sum(1 for r in reviews if r["entity"] == "staff")},
        "issues_by_severity": dict(Counter(i["severity"] for i in issues)),
    }


def main():
    engine = create_engine(admin_url(), hide_parameters=True)
    # The run is recorded in its own transaction first, so a failed load
    # still leaves a 'failed' row behind instead of vanishing with the rollback.
    with engine.begin() as conn:
        run_id = conn.execute(text("INSERT INTO etl_run (status) VALUES ('running') RETURNING run_id")).scalar()
    try:
        with engine.begin() as conn:
            stats = load(conn, run_id)
            conn.execute(text("""
                UPDATE etl_run SET status = 'succeeded', finished_at = NOW(), stats = CAST(:stats AS JSONB)
                WHERE run_id = :run_id
            """), {"stats": json.dumps(stats), "run_id": run_id})
            conn.execute(text("""
                INSERT INTO audit_log (table_name, action, changed_by, row_count, notes)
                VALUES ('warehouse (all tables)', 'ETL_LOAD', 'load_warehouse.py', :rc, :notes)
            """), {
                "rc": sum(stats["rows_loaded"].values()),
                "notes": (f"run {run_id}: students {stats['students_by_match']}; "
                          f"research {stats['research_by_match']}; review queue {stats['review_queue']}; "
                          f"issues {stats['issues_by_severity']}"),
            })
    except Exception as exc:
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE etl_run SET status = 'failed', finished_at = NOW(),
                       stats = jsonb_build_object('error', CAST(:err AS TEXT))
                WHERE run_id = :run_id
            """), {"err": str(exc)[:2000], "run_id": run_id})
        raise

    print(f"ETL run {run_id} succeeded.")
    for key in ("rows_read", "rows_loaded", "students_by_match", "research_by_match",
                "review_queue", "issues_by_severity"):
        print(f"  {key:<20} {stats[key]}")
    print("Unresolved links are waiting in the dashboard's Match Review page.")


if __name__ == "__main__":
    sys.exit(main())
