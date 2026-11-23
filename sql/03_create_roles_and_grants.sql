-- ============================================================
-- 03_create_roles_and_grants.sql
-- Creates one database role per university office, and grants
-- each role access only to its own domain's tables. This is
-- the piece you screenshot at your defense to prove governance
-- is enforced, not just described.
-- Run this THIRD.
--
-- Passwords are NOT in this file. setup_db.py passes them in from
-- .env as psql variables, e.g.:
--   psql -v registry_pw="$REGISTRY_ROLE_PASSWORD" ... -f 03_create_roles_and_grants.sql
-- ============================================================

-- Re-runnable: a role that still holds privileges (e.g. on dgbi_users,
-- which 02 doesn't drop) can't be dropped, so clear those first.
DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['registry_role', 'bursary_role', 'hr_role',
                             'exams_role', 'research_role', 'management_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('DROP OWNED BY %I', r);
            EXECUTE format('DROP ROLE %I', r);
        END IF;
    END LOOP;
END $$;

CREATE ROLE registry_role   LOGIN PASSWORD :'registry_pw';
CREATE ROLE bursary_role    LOGIN PASSWORD :'bursary_pw';
CREATE ROLE hr_role         LOGIN PASSWORD :'hr_pw';
CREATE ROLE exams_role      LOGIN PASSWORD :'exams_pw';
CREATE ROLE research_role   LOGIN PASSWORD :'research_pw';
CREATE ROLE management_role LOGIN PASSWORD :'management_pw';

-- Least privilege: each office reads its own domain, and only the person
-- columns it needs from the shared master tables. Bursary, Exams and
-- Research can see who a record belongs to (key, ID, name, department),
-- never the date of birth, gender, admission lineage or match details
-- that only Registry / HR / Management need. dim_department is reference
-- data (names of departments and faculties), so every office may read it.
GRANT SELECT ON dim_department TO registry_role, bursary_role, hr_role, exams_role, research_role;

-- Registry: admissions/enrolment and the full student master
GRANT SELECT ON dim_student_master, fact_enrolment TO registry_role;

-- Bursary: payments, plus who paid
GRANT SELECT ON fact_finance TO bursary_role;
GRANT SELECT (student_key, matric_no, full_name, department_key) ON dim_student_master TO bursary_role;

-- HR: staffing and the full staff master
GRANT SELECT ON dim_staff_master, fact_staffing TO hr_role;

-- Exams office: results, plus whose they are
GRANT SELECT ON fact_exam_results TO exams_role;
GRANT SELECT (student_key, matric_no, full_name, department_key) ON dim_student_master TO exams_role;

-- Research office: outputs, plus the author (no salary, no HR lineage)
GRANT SELECT ON fact_research_output TO research_role;
GRANT SELECT (staff_key, staff_no, full_name, department_key, designation) ON dim_staff_master TO research_role;

-- Management: read-only access across the warehouse, for the executive
-- dashboard and data-quality oversight. Source (src_*) tables included.
GRANT SELECT ON ALL TABLES IN SCHEMA public TO management_role;

-- Management is also the data steward: the only write it has anywhere is
-- recording match decisions. The warehouse itself is still only ever
-- written by the ETL, which applies those decisions on its next load.
GRANT INSERT, UPDATE ON mdm_match_decision TO management_role;
GRANT USAGE, SELECT ON mdm_match_decision_decision_id_seq TO management_role;

-- All roles may INSERT into audit_log only -- this lets the dashboard app log
-- "who viewed what, when" (view events) without giving any role the ability
-- to read, edit, or delete other roles' audit history, or touch any other table.
GRANT INSERT ON audit_log TO registry_role, bursary_role, hr_role, exams_role, research_role, management_role;
GRANT USAGE, SELECT ON audit_log_log_id_seq TO registry_role, bursary_role, hr_role, exams_role, research_role, management_role;

-- Notice bursary_role, for example, has NO grant on fact_staffing or
-- fact_research_output at all -- not "hidden", genuinely inaccessible --
-- and "SELECT date_of_birth FROM dim_student_master" fails for it too.
-- The dashboard's Access Control page reads these grants live.
