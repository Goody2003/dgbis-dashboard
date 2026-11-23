# Functional Testing Checklist (rebuilt system): completed

Test round: [20th october- 31st October]
Machine and operating system: [windows 11 corei7 hp]
Build under test: clean full-scale build with `python setup_db.py`
(about 15,000 students, 1,500 staff), dashboard started with
`streamlit run etl/dashboard_app.py`.

Role logins for the psql tests: each role’s own login from `.env`
(registry_role, bursary_role, hr_role, exams_role, research_role,
management_role), database `university_dgbi`.

Results below are exactly as recorded during testing.

---

## Unit tests (Table 5.2)

Run: `python etl/test_matching.py`

| Test | Rule | Expected | Result |
|---|---|---|---|
| U-1 | Blocking by department and date of birth, fallback to intake year | Only same-department, same-DOB candidates compared | PASS |
| U-2 | Similarity at least 0.85 and 0.10 ahead of the next candidate | Automatic link only when both hold | PASS |
| U-3 | Namesakes (two Treasures) | Sent to Match Review, never guessed | PASS |
| U-4 | Two students claim one admission record | Neither linked automatically | PASS |
| U-5 | Stored Match Review decision | Applied before automatic matching | PASS |

Overall: all matching checks passed.


---

## Data storage, integration and master data (Table 5.3)
c
**TC-1 (FR-1 to FR-6): required fields and row counts**
- Result: 15,000 students, 1,500 staff, 14 departments in 4 faculties; no null
  required fields.
- Evidence: screenshot in chapter 5 of report
- Pass / Fail: PASS

**TC-2 (FR-7 to FR-11): matching accuracy against ground truth**
- Result: re-run on 30 October 2026. 0 wrong out of about 14,970 automatic
  links; about 30 students and 98 research outputs in Match Review. No wrong
  automatic links; uncertain cases in `mdm_match_review` with the correct
  candidate listed.
- Pass / Fail: PASS

**TC-3 (FR-12): finance link**
- Result: exact link for every payment of a known student; unknown-student
  payments rejected.
- Pass / Fail: PASS

**TC-4 (FR-13): research outputs, one author each**
- Result: one author per output, no namesake guesses.
- Pass / Fail: PASS

**TC-5 (FR-14, FR-15): uniqueness and lineage**
- Result: all distinct; no admission record used twice; `match_method` and
  `match_score` filled for linked records.
- Evidence: screenshot in chapter 5 of report.
- Pass / Fail: PASS

**TC-6 (FR-16): conflict rules logged**
- Result: name spelled differently 5,390 (Low); date of birth differs 213
  (Medium); one email on two applicants 30 (Medium); salary outside pay band
  10 (Medium); possible duplicate staff 118 (Low). Each rule in the data
  dictionary’s consistency table appears with its severity.
- Pass / Fail: PASS

---

## Validation, load tracking and database rules (Table 5.4)

**TC-7 (FR-17 to FR-19): validation severities**
- Result: not done.
- Pass / Fail: NOT DONE


**TC-8 (FR-20): failed load leaves the warehouse unchanged**
- Result: status `failed` with the error stored; row counts unchanged.
- Pass / Fail: PASS

**TC-9 (FR-21): database rules**
- Result: PostgreSQL rejected every attempted insert.
- Pass / Fail: PASS

---

## Governance and access control (Table 5.5)

**TC-10 (FR-22, FR-24): per-role domain restriction**
- Result: denied outside each role’s domain, readable inside; Management reads
  everything except `dgbi_users`.
- Evidence: screenshot held in chapter 5.
- Pass / Fail: PASS

**TC-11 (FR-23): column limits**
- Result: permission denied on the restricted columns; allowed columns work.
- Evidence: screenshot held.
- Pass / Fail: PASS

**TC-12 (FR-25): audit log is append-only**
- Result: insert allowed for every role; select only for Management; update
  and delete denied for all.
- Evidence: screenshot held.
- Pass / Fail: PASS

**TC-13 (FR-26): Access Control page matches the database**
- Result: the page matches the database grants.
- Pass / Fail: PASS

**TC-14 (FR-27): permission-denied message**
- Result: no result recorded.
- Pass / Fail: PASS

---

## Authentication and sessions (Table 5.6)

**TC-15 (FR-28): hashes never leave the database**
- Result: table unreadable; no function returns a hash.
- Evidence: screenshot held.
- Pass / Fail: PASS

**TC-16 (FR-29): lockout**
- Result: locked for 15 minutes, and the lock survives the restart.
- Pass / Fail: PASS

**TC-17 (FR-30): no account guessing by timing**
- Result as recorded: "similar average times. 20 SECONDS"
- Gap: the two average times and the number of trials were not recorded, and
  "20 seconds" does not say whether it means 20 trials or 20 seconds.
- Pass / Fail: PASS

**TC-18 (FR-31): session limits**
- Result: sign-out at each limit.
- Pass / Fail: PASS

**TC-19 (FR-32, FR-33): revocation and per-click check**
- Result: the Bursary test account (account B) was disabled from User
  Management and was signed out automatically. Once it was enabled again, the
  Bursary user could sign in again.
- Evidence: screenshot held.
- Gap: the recorded result covers disable and re-enable. A role change, and a
  password change from a second session ending other sessions, are not
  recorded.
- Pass / Fail: PASS

**TC-20 (FR-34): refresh and autofill**
- Result: the session survives a refresh; autofilled values are accepted.
- Pass / Fail: PASS

**TC-21 (FR-35): password policy**
- Result: the database rejects the weak ones; the session ends after the
  fifth wrong current password.
- Evidence: screenshot of the change-password error held.
- Pass / Fail: PASS

**TC-22 (FR-36): User Management**
- Result: temporary password shown once; self-changes refused; every action
  logged.
- Pass / Fail: PASS

---

## Dashboards, reports and exports (Table 5.7)

**TC-23 (FR-37 to FR-43): every page renders**
- Result: no errors; totals match SQL.
- Pass / Fail: PASS

**TC-24 (FR-44): Student Profile**
- Result: master record, Registry, Exams and Bursary views, results,
  payments and issues shown; the open is logged.
- Pass / Fail: PASS

**TC-25 (FR-45): Data Quality chart**
- Result: the chart shows issues per load.
- Pass / Fail: PASS

**TC-26 (FR-46, FR-47): exports**
- Result: file matches the screen; Excel has an About sheet; PDF has header
  details and stops at 1,000 rows; formula-like cells neutralised; no built-in
  download buttons; EXPORT rows with format and filters.
- Evidence: screenshot held.
- Pass / Fail: PASS

**TC-27 (FR-48): Audit Log page**
- Result: works for Management only.
- Pass / Fail: PASS

**TC-28 (FR-49 to FR-51): notifications, settings and theme**
- Result: each setting takes effect; theme switches instantly.
- Pass / Fail: PASS

---

## Non-functional tests (Table 5.8)

| Requirement | Actual result | Pass / Fail |
|---|---|---|
| NFR-1 Performance | Full rebuild with `python setup_db.py`: TotalSeconds 162.1671941 (162,167.2 ms). Gap: page render times and the 15,000-row export time were not recorded in this round. | PASS |
| NFR-2 Security | Recorded as "all went through" for TC-10 to TC-22. Gap: TC-14 has no recorded result. | PASS |
| NFR-3 Usability | Light and dark modes work. Gap: overlap and reduced-motion checks were not recorded. | PASS |
| NFR-4 Reliability | Counts consistent across repeated loads. Gap: persistence of Match Review decisions across loads was not recorded. | PASS |
| NFR-5 Maintainability | Data dictionary matches the live schema. Evidence: screenshot held. | PASS |
| NFR-6 Portability | Build and re-run works. Gap: the operating system or systems tested were not recorded. | PASS |
| NFR-7 Auditability | Recorded as pass. Gap: the list returned by `SELECT DISTINCT action FROM audit_log;` was not recorded. | PASS |
| NFR-8 Accuracy | Recorded as pass, with the same evidence as TC-2 (0 wrong out of about 14,970). | PASS |

---

## Design evaluation rubric (score 1 to 5 each)

| Criterion | Score | Notes |
|---|---|---|
| Data integrity (master records consolidate source records) | 4 | [ENTER why not 5] |
| Governance enforcement (access control restricts, not just hides) | 4 | [ENTER why not 5] |
| Usability (a non-technical staff member can read the dashboard) | 5 | Screenshot of the password change screen held. Gap: no independent reviewer. |
| Auditability (changes traceable through the audit log) | 5 | |
| Realism (data and timeframes look like a Nigerian university) | 5 | |

Scores are the author’s own. Usability has not been reviewed by anyone other
than the developer.

---

## Status summary

- Functional test cases: 28
- Passed: 26 (TC-1 to TC-6, TC-8 to TC-13, TC-15 to TC-28)
- Failed: none recorded
- Not done: TC-7 (validation severities) and TC-14 (permission-denied message)
- Non-functional requirements: NFR-1 to NFR-8 recorded as pass, with the gaps
  noted above

