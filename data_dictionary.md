# Data Dictionary — University DGBI System

This documents the "standardized definitions" and "data ownership" parts of
the governance model described in Section 1.4/2.1.2 — who owns each piece
of data, what it means, and where it lives in the governed warehouse.
Reference this in Chapter 3 (system design) or as an appendix. Every column
of every warehouse table is listed below, and the list is checked against
the live schema by test case TC-24 in `functional_testing_checklist.md`.

## Faculty and department structure

Fourteen departments grouped under four faculties, replacing the earlier
flat six-department list. `dim_department.faculty` is now populated with
real values (it existed in the schema from the start but was hardcoded to
`'Not specified'` until this revision).

| Faculty | Departments |
|---|---|
| Faculty of Computing and Information Technology | Computer Science, Information Technology, Software Engineering, Cybersecurity |
| Faculty of Management and Social Sciences | Accounting, Business Administration, Economics, Mass Communication, Political Science |
| Faculty of Science | Biochemistry, Microbiology, Physics |
| Faculty of Arts and Humanities | English Language, History and International Studies |

Computing is weighted heaviest in enrolment generation, reflecting
Goodness's own institution's IT focus. Department sizes remain uneven
(not a flat 1-in-14 split) for the same realism reasons noted below under
"Population scale and realism basis."

## Ownership by domain

| Domain | Owning office | DB role | Source table(s) |
|---|---|---|---|
| Admissions & enrolment | Registry | `registry_role` | `src_admissions` |
| Examinations | Exams office | `exams_role` | `src_examinations` |
| Finance | Bursary | `bursary_role` | `src_finance` |
| Staffing | HR | `hr_role` | `src_hr_staff` |
| Research | Directorate of Research | `research_role` | `src_research` |
| Cross-domain oversight | University management | `management_role` | all of the above |

The owning office is the single authority for correcting errors in its
domain — e.g. only Registry can correct a mis-recorded admission year;
Bursary cannot edit it, even though Bursary's fee records reference it.

## dim_department

| Field | Definition | Owner |
|---|---|---|
| `department_key` | Internal surrogate key, referenced by the student, staff and fact tables | System-generated |
| `department_name` | Name of the academic department (one of the fourteen listed above) | Registry |
| `faculty` | Faculty the department belongs to (one of the four listed above) | Registry |

**Standardized definition:** every department belongs to exactly one
faculty, and dashboards group departments by that faculty.

## dim_student_master

| Field | Definition | Owner |
|---|---|---|
| `student_key` | Internal surrogate key, not shown to users | System-generated |
| `matric_no` | The single trusted student identifier, sourced from Examinations' numbering scheme | Exams office |
| `full_name` | The trusted spelling of the student's name, taken from Admissions (the first office to record it) | Registry |
| `department_key` | Student's registered department | Registry |
| `admission_year` | Year the student was admitted | Registry |
| `gender` | Student's gender, sourced from Admissions (matches the trusted name/year source); empty until the student is linked to an admission record | Registry |
| `date_of_birth` | Student's date of birth, from Admissions once linked, otherwise from the exam office's bio-data | Registry |
| `source_admission_id` / `source_matric_no` / `source_reg_number` | Kept for traceability — shows which raw source-system records were merged into this one master record. `source_admission_id` is unique: one admission record can never feed two students | System-generated (MDM matching process) |
| `match_method` | How the admission record was linked: `auto` (one confident candidate), `steward` (decided in Match Review), `pending_review` (ambiguous, waiting in Match Review) or `unmatched` (no admission record found) | System-generated (MDM matching process) |
| `match_score` | Name similarity (0–1) of the accepted link | System-generated (MDM matching process) |

**Standardized definition:** "student" means one row per admitted person,
regardless of how many source-system records (admissions, exam, finance)
originally referred to them under different spellings or ID formats.

**Matching rule:** the systems share no student ID, so Admissions and
Exams records are linked by name — but only among candidates in the same
department with the same date of birth (or, if the date of birth was
mis-keyed, the same intake year). A link is made automatically only when
exactly one candidate's name similarity is at least 0.85 and at least 0.10
ahead of the next candidate. Two applicants with the same name in the same
department (e.g. two "Treasure Okafor"s) are never guessed between: the
record goes to Match Review, and a person's decision there is applied on
every later load. Finance records are linked exactly, by converting the
registration number to the matric number.

## dim_staff_master

| Field | Definition | Owner |
|---|---|---|
| `staff_key` | Internal surrogate key | System-generated |
| `staff_no` | Trusted staff identifier | HR |
| `full_name` | Trusted spelling of staff name | HR |
| `department_key` | Staff's department | HR |
| `designation` | Job title / rank | HR |
| `gender` | Staff member's gender | HR |
| `source_staff_record_id` | The HR record this master was built from (traceability); `staff_no` is derived from it, so it stays the same on every load | System-generated |

## fact_enrolment

| Field | Definition | Owner |
|---|---|---|
| `enrolment_id` | Internal surrogate key of the enrolment record | System-generated |
| `session` | Academic session, format `YYYY/YYYY+1` | Registry |
| `status` | `Active` once the student is linked to their admission record, `Unverified` while that link is awaiting review or missing | Registry |

**Standardized definition:** "session" always means the academic year in
`YYYY/YYYY+1` format — every fact table that references a session uses
this exact format, so cross-domain reports (e.g. enrolment vs. fee
payments in the same session) always join cleanly.

## fact_exam_results

| Field | Definition | Owner |
|---|---|---|
| `result_id` | Internal surrogate key of the exam result record | System-generated |
| `student_key` | Links the result to the student's master record (`dim_student_master`) | System-generated (MDM matching process) |
| `course_code` | Course identifier | Exams office |
| `score` | Numeric score, 0–100 (enforced by a CHECK constraint) | Exams office |
| `session` | Academic session the result belongs to, format `YYYY/YYYY+1` | Exams office |
| `semester` | First or Second | Exams office |
| `source_exam_record_id` | The exam-office record this result came from (traceability) | System-generated |

A student has at most one result per course, session and semester
(enforced by a UNIQUE constraint); duplicate entries are rejected by the
load and listed as data-quality issues.

**Standardized definition:** "pass" means `score >= 40`, applied
consistently across the dashboards and evaluation reporting.

## fact_finance

| Field | Definition | Owner |
|---|---|---|
| `finance_id` | Internal surrogate key of the payment record | System-generated |
| `student_key` | Links the payment to the student's master record (`dim_student_master`) | System-generated (MDM matching process) |
| `amount_paid` | Amount paid, in naira (₦), never negative (enforced by a CHECK constraint) | Bursary |
| `fee_type` | Category of fee (e.g. Tuition) | Bursary |
| `session` | Academic session the payment applies to | Bursary |
| `source_payment_id` | The bursary record this payment came from (traceability) | System-generated |

## fact_staffing

| Field | Definition | Owner |
|---|---|---|
| `staffing_id` | Internal surrogate key of the staffing record | System-generated |
| `staff_key` | Links the record to the staff member's master record (`dim_staff_master`) | System-generated (MDM matching process) |
| `department_key` | Department the staff member belongs to (`dim_department`) | HR |
| `salary` | Monthly salary, in naira (₦), never negative (enforced by a CHECK constraint). Checked against the rank's pay band (Assistant Lecturer ₦180k–260k, Lecturer II ₦240k–340k, Lecturer I ₦320k–430k, Senior Lecturer ₦410k–540k, Professor ₦520k–650k); a salary outside it is loaded but flagged | HR |
| `date_employed` | Date of first employment | HR |

## fact_research_output

| Field | Definition | Owner |
|---|---|---|
| `research_id` | Internal surrogate key of the research output record | System-generated |
| `staff_key` | Links the output to the researcher's master record (`dim_staff_master`) | System-generated (MDM matching process) |
| `title` | Research output title | Research office |
| `year` | Year of output | Research office |
| `funding_amount` | Associated funding, in naira (₦), 0 if unfunded, never negative (enforced by a CHECK constraint) | Research office |
| `source_research_id` | The research-office record this output came from (traceability) | System-generated |
| `match_method` / `match_score` | How the output was attributed to its author: `auto` or `steward` (see dim_student_master), and the name similarity of that link. Outputs that can't be attributed with confidence wait in Match Review and are not loaded until resolved | System-generated (MDM matching process) |

## audit_log

| Field | Definition | Owner |
|---|---|---|
| `log_id` | Internal surrogate key of the audit entry | System-generated |
| `action` | Type of event: `ETL_LOAD`, `LOGIN`, `LOGOUT`, `VIEW`, `VIEW_RECORD` (one student's full profile opened), `EXPORT` (with format and filters), `MATCH_DECISION`, `PASSWORD_CHANGE`, `PASSWORD_CHANGE_FAILED`, `PASSWORD_RESET`, `USER_CREATE`, `USER_ROLE`, `USER_ENABLE` or `USER_DISABLE` | System-generated |
| `table_name` | Name of the table or area the logged action applies to | System-generated |
| `changed_by` | Process or person responsible | System-generated |
| `changed_at` | Date and time the action was logged | System-generated |
| `row_count` | Number of rows affected by the load | System-generated |
| `notes` | Free-text description of the logged action | System-generated |

**Standardized definition:** every warehouse load writes exactly one
audit row summarising what changed — this is the system's lineage
record, referenced in Chapter 3 as evidence data changes are traceable.

## etl_run

| Field | Definition | Owner |
|---|---|---|
| `run_id` | Number of the warehouse load | System-generated |
| `started_at` / `finished_at` | When the load started and finished | System-generated |
| `status` | `running`, `succeeded` or `failed` (a failed load leaves the warehouse unchanged) | System-generated |
| `stats` | Counts for the load: rows read per source, rows loaded per table, how records were matched, review-queue size and issues by severity (or the error, if it failed) | System-generated |

## dq_issue

| Field | Definition | Owner |
|---|---|---|
| `issue_id` | Internal surrogate key | System-generated |
| `run_id` | The load that found the issue (`etl_run`) | System-generated |
| `dataset` | Table the problem record belongs to | System-generated |
| `rule` | The data-quality rule it broke, e.g. "Score outside 0-100" | System-generated |
| `severity` | `High` (row rejected, never loaded), `Medium` (loaded, needs attention) or `Low` (for information) | System-generated |
| `record_ref` | The record, e.g. `src_examinations #812` | System-generated |
| `detail` | What exactly was wrong | System-generated |

Issues are kept for the last 20 loads, so the number of problems can be
tracked from one load to the next.

### Consistency rules (when systems disagree)

One system is the authority for each fact; the master record takes its
value and the disagreement is recorded as an issue:

| Fact | Authority | Rule recorded when another system differs | Severity |
|---|---|---|---|
| Student name | Registry (once linked); otherwise the exams office's most common spelling, tidied | Name spelled differently across systems | Low |
| Date of birth | Registry | Date of birth differs from Registry | Medium |
| Applicant email | Registry | Email shared by different applicants | Medium |
| Payer name | Registry/Exams (the student's record) | Payer name differs from student | Medium |
| Salary | HR, within the rank's pay band | Salary outside rank's pay band | Medium |
| Staff identity | HR | Possible duplicate staff record (same name, department and gender) | Low |

## mdm_match_review

| Field | Definition | Owner |
|---|---|---|
| `review_id` | Internal surrogate key | System-generated |
| `run_id` | The load that queued it | System-generated |
| `entity` | `student` or `staff` | System-generated |
| `source_table` / `source_key` / `source_name` / `source_context` | The record that could not be linked with confidence (matric number for students, research ID for staff) | System-generated |
| `candidates` | The plausible records it could be, with their name similarity | System-generated |
| `reason` | Why a person is needed (e.g. several applicants share this name in the same department) | System-generated |

Rebuilt on every load.

## mdm_match_decision

| Field | Definition | Owner |
|---|---|---|
| `decision_id` | Internal surrogate key | System-generated |
| `entity` / `source_key` | The record decided on (one decision per record) | University management |
| `target_key` | The admission (students) or HR staff record (staff) it is the same person as; empty means "not the same person as any candidate" | University management |
| `decided_by` / `decided_at` / `note` | Who decided, when, and why | University management |

Unlike the review queue, decisions survive every reload: the load applies
them before any automatic matching. University management is the only role
that can write here, and it cannot write to any warehouse table.

## dgbi_users and dgbi_login_attempt (dashboard accounts)

No dashboard role can read these tables. They are reached only through
`SECURITY DEFINER` functions in `sql/dgbi_auth_setup.sql`, which never
return a password hash.

| Field | Definition |
|---|---|
| `employment_email`, `full_name`, `role_key`, `department` | The account and the office role it signs in as |
| `password_hash` | bcrypt (cost 10). Policy: 10–128 characters, at least one letter and one digit, enforced in the database |
| `is_active` | Disabled accounts cannot sign in, and their open sessions end within a minute |
| `session_epoch` | Increased on sign-out, password change, role change and deactivation; every session token carries the epoch it was issued under, so this ends all of the account's sessions |
| `last_login_at`, `password_changed_at`, `created_at` | Account activity |
| `dgbi_login_attempt` | Every sign-in attempt (email, time, success). Five failures within 15 minutes lock the email for 15 minutes; rows older than 90 days are pruned |

Sessions expire after 30 minutes without activity and after 8 hours in all.

---

## Data sensitivity tiers

Adapted from common data-classification practice — each table is tiered so
access rules can be justified by sensitivity, not just by department.

| Tier | Meaning | Tables |
|---|---|---|
| Tier 1 (Public) | No restriction needed if disclosed | `dim_department` |
| Tier 2 (Internal) | Internal planning data, low individual risk | `fact_enrolment`, `fact_research_output`, `etl_run` |
| Tier 3 (Restricted) | Tied to an identifiable individual, moderate sensitivity | `dim_student_master`, `dim_staff_master`, `fact_exam_results`, `audit_log`, `dq_issue`, `mdm_match_review`, `mdm_match_decision` |
| Tier 4 (Highly restricted) | Financial/compensation data on an identifiable individual | `fact_finance`, `fact_staffing` |

The role-based access grants in `sql/03_create_roles_and_grants.sql` are
column-level where an office only needs to know whose record it is: Bursary
and Exams read `student_key`, `matric_no`, `full_name` and
`department_key` from `dim_student_master` (never date of birth, gender or
match details), and Research reads `staff_key`, `staff_no`, `full_name`,
`department_key` and `designation` from `dim_staff_master`. The dashboard's
Access Control page reads these grants live from PostgreSQL. Grants are
deliberately tightest on Tier 4 tables — Bursary and HR are the only
domain roles with SELECT on `fact_finance`/`fact_staffing` respectively,
and neither can see the other's Tier 4 table. University management has
read access to every table for oversight, including both Tier 4 tables
and the audit log, which is read-only for it and closed to all other roles.

## Access logging

Application logins, every dashboard view, every student profile opened,
every report export and every account change are logged to `audit_log`
(see its `action` values above). Exports are only possible through the
Reports, Data Quality and Audit Log pages (CSV, Excel or PDF); the tables'
own download and copy controls are switched off in `.streamlit/config.toml`,
so no export goes unrecorded.
recording which database role used the system and when — separate from
the `ETL_LOAD` rows that record data changes. Together these answer both
"what changed" and "who looked at what," matching the "audit logging"
requirement for school data governance systems.

## Population scale and realism basis

The synthetic dataset is scaled against real figures from
institution rather than a generic estimate:Two
further design choices were grounded against the University of Ibadan's
2024 institutional fact book (a large federal university, used here only
as a proportions reference, not copied at UI's actual scale of ~36,850
students):

- **Student:staff ratio.** UI runs roughly 1 staff member (academic +
  non-academic combined) per 4.8 students, reflecting a large federal
  university's administrative bureaucracy. This system uses a leaner
  ~1:10 ratio, more typical of a private university (1,500 staff for
  15,000 students).
- **Department size distribution.** Real faculties are not evenly sized —
  UI's Arts faculty (3,115 students) is over 15 times the size of its
  Dentistry faculty (186). This system's fourteen departments are
  generated with uneven weights (Computing heaviest) rather than a
  uniform 1-in-14 split, so enrolment numbers vary department to
  department the way a real institution's would.

## Acknowledged limitations

This prototype implements role-based access, ownership, standardized
definitions, data sensitivity tiering, an audit trail (data changes,
logins, access views and exports), and data quality constraints (e.g.
exam scores constrained to 0–100, monetary fields constrained to
non-negative). It does **not** implement, and these are explicitly out of
scope for a single-developer master's prototype:

- Encryption at rest or in transit
- Formal legal compliance workflows (e.g. NDPR, FERPA, GDPR)
- Consent management (tracking parental/student consent for data sharing)
- Automated data lifecycle management (archival/deletion after graduation)
- Disaster recovery / automated backup scheduling
- Third-party vendor security vetting
- Budget-to-academic-outcome linkage or procurement workflow automation


