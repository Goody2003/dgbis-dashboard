"""
generate_synthetic_data.py

Populates the five src_* tables with realistic but fake data,
and deliberately introduces the fragmentation problem: the same
student appears with slightly different spellings/IDs across
admissions, exams, and finance. This gives your ETL script (the
next file) something real to clean up.

It also seeds a small number of plainly invalid rows (scores over 100,
duplicate results, malformed registration numbers, negative payments),
the kind of keying errors real legacy systems contain, so the ETL's
validation rules have something to catch.

Run this AFTER creating the source tables (01_create_source_tables.sql).
"""

import random
from datetime import date, timedelta

from faker import Faker
from sqlalchemy import MetaData, Table, create_engine, insert

from db import admin_url

fake = Faker()
Faker.seed(42)
random.seed(42)

# Nigerian name pools -- mixed deliberately, since real Nigerian names commonly
# combine an English first name with a Yoruba/Igbo/Hausa surname (or the reverse),
# alongside fully traditional names. Faker's default name generator has no
# Nigerian locale, so this replaces it entirely. Split by gender so a
# generated name's gender is consistent (not guessed after the fact), and so
# the dataset can report gender breakdowns the way a real institutional
# fact book does (see the University of Ibadan reference in data_dictionary.md).
NG_FIRST_NAMES_MALE = [
    "Adebayo", "Ayodele", "Babatunde", "Femi", "Tunde", "Oluwaseun", "Taiwo",
    "Chukwuemeka", "Chinedu", "Obinna", "Emeka", "Nnamdi", "Uchenna", "Ebubechukwu", "Kelechi",
    "Abubakar", "Musa", "Ibrahim", "Suleiman", "Yusuf", "Aliyu",
    "David", "Peter", "Samuel", "Emmanuel", "Daniel", "Victor", "Michael",
]

NG_FIRST_NAMES_FEMALE = [
    "Temitope", "Folake", "Bukola", "Aderonke", "Yetunde", "Bisi", "Damilola",
    "Chiamaka", "Ngozi", "Ifeoma", "Chidinma", "Amarachi", "Adaeze",
    "Fatima", "Aisha", "Zainab", "Hauwa", "Amina", "Maryam",
    "Grace", "Mary", "Blessing", "Joy", "Faith", "Comfort", "Precious", "Gift", "Treasure",
]

NG_SURNAMES = [
    "Okafor", "Okonkwo", "Adeyemi", "Balogun", "Abdullahi", "Mohammed", "Eze",
    "Nwosu", "Yusuf", "Bello", "Ogundipe", "Chukwu", "Onyekwere", "Musa", "Okoro",
    "Danjuma", "Suleiman", "Ojo", "Fashola", "Obi", "Adebayo", "Ibrahim",
    "Nwachukwu", "Sanni", "Uba", "Ekwueme", "Garba", "Adegoke", "Nnamdi", "Yakubu",
]


def nigerian_name_and_gender() -> tuple[str, str]:
    gender = random.choice(["Male", "Female"])
    pool = NG_FIRST_NAMES_MALE if gender == "Male" else NG_FIRST_NAMES_FEMALE
    return f"{random.choice(pool)} {random.choice(NG_SURNAMES)}", gender


def nigerian_email(full_name: str, tag: int) -> str:
    """tag is unique per applicant (a random 1-99 used to hand two different
    applicants the same address; the ETL now checks for exactly that)."""
    first, last = full_name.split(" ", 1)
    return f"{first.lower()}.{last.lower().replace(' ', '')}{tag}@university.edu.ng"


# Monthly pay band per rank. Salaries used to be uniform 180k-650k for every
# rank, so a Professor could earn less than an Assistant Lecturer. Keep in
# step with SALARY_BANDS in load_warehouse.py, which flags any salary outside it.
SALARY_BANDS = {
    "Assistant Lecturer": (180000, 260000),
    "Lecturer II": (240000, 340000),
    "Lecturer I": (320000, 430000),
    "Senior Lecturer": (410000, 540000),
    "Professor": (520000, 650000),
}

FACULTIES = [
    ("Faculty of Computing and Information Technology", [
        ("Computer Science", 12),
        ("Information Technology", 10),
        ("Software Engineering", 9),
        ("Cybersecurity", 7),
    ]),
    ("Faculty of Management and Social Sciences", [
        ("Accounting", 11),
        ("Business Administration", 10),
        ("Economics", 9),
        ("Mass Communication", 8),
        ("Political Science", 6),
    ]),
    ("Faculty of Science", [
        ("Biochemistry", 6),
        ("Microbiology", 5),
        ("Physics", 3),
    ]),
    ("Faculty of Arts and Humanities", [
        ("English Language", 2.5),
        ("History and International Studies", 1.5),
    ]),
]
# Flattened for the generator loops below -- order matters, both lists stay
# aligned by index. DEPARTMENT_TO_FACULTY is what finally puts real data
# into dim_department's 'faculty' column, which existed but was always
# hardcoded to 'Not specified' until now.
DEPARTMENTS = [dept for _, depts in FACULTIES for dept, _ in depts]
DEPARTMENT_WEIGHTS = [weight for _, depts in FACULTIES for _, weight in depts]
DEPARTMENT_TO_FACULTY = {dept: faculty for faculty, depts in FACULTIES for dept, _ in depts}
# Uneven weights so department sizes look real (a real university's Arts
# faculty is nothing like the same size as its Dentistry faculty) --
# roughly reflecting relative subject popularity in Nigerian universities,
# with Computing weighted heaviest to match Goodness's own institution's
# IT focus.

# Scaled to a small/mid private Nigerian university (~4,000 students).
# Staff count follows a leaner private-university student:staff ratio
# (~1:10) rather than a large federal university's ratio (closer to
# 1:5 once non-academic/administrative staff are included) -- see
# data_dictionary.md for the reasoning.
# Scaled against real figures from Goodness's own institution (Miva Open
# University): her MSc IT cohort alone runs 800-1,000 students, across 3
# concurrent MIT cohorts, plus ~5 other masters programmes -- putting
# postgraduate enrolment alone realistically above 5,000. Undergraduate is
# larger still. Total below is set to reflect that, not a generic "small
# private university" guess. Staff follows the same leaner ~1:10
# private-university ratio used before -- see data_dictionary.md.
N_STUDENTS = 15000
N_STAFF = 1500


def messy_name(name: str) -> str:
    """Occasionally corrupt a name's spelling, to simulate re-typing
    the same person's details in a separate legacy system."""
    if random.random() < 0.15:
        # swap two adjacent letters somewhere in the surname
        parts = name.split(" ")
        if len(parts) > 1 and len(parts[-1]) > 3:
            i = random.randint(0, len(parts[-1]) - 2)
            surname = list(parts[-1])
            surname[i], surname[i + 1] = surname[i + 1], surname[i]
            parts[-1] = "".join(surname)
            return " ".join(parts)
    return name


def make_matric_no(year: int, seq: int) -> str:
    return f"{year}/{seq:04d}"


def make_reg_number(matric_no: str) -> str:
    """Bursary uses its own format instead of the matric number,
    e.g. '2021/0034' becomes 'REG-2021-0034'."""
    year, seq = matric_no.split("/")
    return f"REG-{year}-{seq}"


def random_dob(admission_year: int) -> date:
    """Students are admitted aged 16-25."""
    born = date(admission_year - random.randint(16, 25), 1, 1)
    return born + timedelta(days=random.randint(0, 364))


def mis_keyed_dob(dob: date) -> date:
    """A second system occasionally re-types the date of birth wrongly:
    day and month swapped (when that's still a valid date), or one day off."""
    if random.random() >= 0.015:
        return dob
    if dob.day <= 12 and dob.day != dob.month:
        return dob.replace(day=dob.month, month=dob.day)
    return dob + timedelta(days=1)


def bulk_insert(conn, table_name: str, rows: list[dict]) -> None:
    """One batched multi-row INSERT per table instead of one round trip per
    row (the original loops issued ~85,000 separate INSERT statements)."""
    if rows:
        conn.execute(insert(Table(table_name, MetaData(), autoload_with=conn)), rows)


def main():
    engine = create_engine(admin_url(), hide_parameters=True)

    students = []
    for i in range(N_STUDENTS):
        year = random.randint(2019, 2026)
        name, gender = nigerian_name_and_gender()
        matric_no = make_matric_no(year, i + 1)
        students.append({
            "true_name": name,
            "gender": gender,
            "department": random.choices(DEPARTMENTS, weights=DEPARTMENT_WEIGHTS, k=1)[0],
            "admission_year": year,
            "date_of_birth": random_dob(year),
            "matric_no": matric_no,
            "reg_number": make_reg_number(matric_no),
        })

    staff = []
    for i in range(N_STAFF):
        staff_name, staff_gender = nigerian_name_and_gender()
        staff.append({
            "true_name": staff_name,
            "gender": staff_gender,
            "department": random.choices(DEPARTMENTS, weights=DEPARTMENT_WEIGHTS, k=1)[0],
            "designation": random.choice(
                ["Lecturer I", "Lecturer II", "Senior Lecturer", "Professor", "Assistant Lecturer"]
            ),
        })

    # --- src_admissions: the "clean" source, names spelled correctly ---
    admissions = [{
        "applicant_name": s["true_name"],
        "department": s["department"],
        "admission_year": s["admission_year"],
        "email": nigerian_email(s["true_name"], i + 1),
        "status": "Admitted",
        "gender": s["gender"],
        "date_of_birth": s["date_of_birth"],
    } for i, s in enumerate(students)]
    # keying error: an applicant's email typed in from another applicant's form
    for row in random.sample(admissions, k=len(admissions) // 1000):
        row["email"] = random.choice(admissions)["email"]

    # --- src_examinations: names occasionally mis-typed, uses matric_no ---
    exams = []
    for s in students:
        exam_dob = mis_keyed_dob(s["date_of_birth"])   # keyed once on the student's bio-data form
        for course_num in range(1, random.randint(3, 6)):
            exams.append({
                "student_name": messy_name(s["true_name"]),
                "matric_no": s["matric_no"],
                "date_of_birth": exam_dob,
                "course_code": f"{s['department'][:3].upper()}{100 + course_num}",
                "score": round(random.uniform(35, 95), 2),
                "session": f"{s['admission_year']}/{s['admission_year']+1}",
                "semester": random.choice(["First", "Second"]),
            })
    # keying errors the ETL must reject: scores outside 0-100, results entered twice
    for row in random.sample(exams, k=len(exams) // 1000):
        row["score"] = random.choice([104.5, 112.0, -3.0])
    exams += [dict(row) for row in random.sample(exams, k=len(exams) * 3 // 1000)]

    # --- src_finance: names occasionally mis-typed, uses reg_number ---
    finance = [{
        "student_name": messy_name(s["true_name"]),
        "reg_number": s["reg_number"],
        "amount_paid": random.choice([45000, 65000, 75000]),
        "fee_type": "Tuition",
        "session": f"{s['admission_year']}/{s['admission_year']+1}",
    } for s in students]
    for row in random.sample(finance, k=len(finance) // 500):
        row["reg_number"] = row["reg_number"].replace("-", "", 1)   # 'REG2021-0034'
    for row in random.sample(finance, k=len(finance) // 1000):
        row["amount_paid"] = -row["amount_paid"]

    # --- src_hr_staff ---
    hr = [{
        "staff_name": st["true_name"],
        "department": st["department"],
        "designation": st["designation"],
        "salary": random.randint(*SALARY_BANDS[st["designation"]]),
        "date_employed": fake.date_between(start_date="-15y", end_date="-1y"),
        "gender": st["gender"],
    } for st in staff]
    # keying error: a salary entered against the wrong rank
    for row in random.sample(hr, k=len(hr) // 100):
        row["salary"] = random.randint(180000, 650000)

    # --- src_research: only some staff have research records; the research
    # office records the author's department, but not always ---
    research = [{
        "staff_name": st["true_name"],
        "department": st["department"] if random.random() >= 0.05 else None,
        "title": fake.sentence(nb_words=8).rstrip("."),
        "year": random.randint(2020, 2026),
        "funding_amount": random.choice([0, 250000, 500000, 1200000]),
    } for st in random.sample(staff, k=int(N_STAFF * 0.6))]

    with engine.begin() as conn:
        bulk_insert(conn, "src_admissions", admissions)
        bulk_insert(conn, "src_examinations", exams)
        bulk_insert(conn, "src_finance", finance)
        bulk_insert(conn, "src_hr_staff", hr)
        bulk_insert(conn, "src_research", research)

    print(f"Inserted {N_STUDENTS} students across admissions/exams/finance "
          f"and {N_STAFF} staff across HR/research.")
    print("Some names and dates of birth were deliberately mis-typed between "
          "tables, and a few invalid rows seeded, for the ETL to clean up.")


if __name__ == "__main__":
    main()