-- ============================================================
-- 02_create_warehouse_tables.sql
-- This is the "governed" side: master data (one trusted record
-- per student/staff) plus fact tables the dashboards read from,
-- and the tables that track every load, every data-quality issue
-- and every record-matching decision.
-- Run this SECOND, after 01_create_source_tables.sql.
-- ============================================================

DROP TABLE IF EXISTS fact_research_output CASCADE;
DROP TABLE IF EXISTS fact_staffing CASCADE;
DROP TABLE IF EXISTS fact_finance CASCADE;
DROP TABLE IF EXISTS fact_exam_results CASCADE;
DROP TABLE IF EXISTS fact_enrolment CASCADE;
DROP TABLE IF EXISTS dim_staff_master CASCADE;
DROP TABLE IF EXISTS dim_student_master CASCADE;
DROP TABLE IF EXISTS dim_department CASCADE;
DROP TABLE IF EXISTS mdm_match_review CASCADE;
DROP TABLE IF EXISTS mdm_match_decision CASCADE;
DROP TABLE IF EXISTS dq_issue CASCADE;
DROP TABLE IF EXISTS etl_run CASCADE;
DROP TABLE IF EXISTS audit_log CASCADE;

-- ---------- Master data (MDM layer) ----------

CREATE TABLE dim_department (
    department_key   SERIAL PRIMARY KEY,
    department_name  VARCHAR(100) UNIQUE NOT NULL,
    faculty          VARCHAR(100) NOT NULL
);

-- How a master record's source records were linked:
--   auto           - exactly one confident candidate, linked by the ETL
--   steward        - linked (or explicitly not linked) by a person in Match Review
--   pending_review - ambiguous (e.g. two applicants with the same name); waiting in Match Review
--   unmatched      - no candidate found in the other system
CREATE TABLE dim_student_master (
    student_key      SERIAL PRIMARY KEY,
    matric_no        VARCHAR(30) UNIQUE NOT NULL CHECK (matric_no ~ '^\d{4}/\d{4,}$'),
    full_name        VARCHAR(150) NOT NULL,
    department_key   INT NOT NULL REFERENCES dim_department(department_key),
    admission_year   INT,
    gender           VARCHAR(10) CHECK (gender IN ('Male', 'Female')),
    date_of_birth    DATE,
    -- lineage: which raw source-system records this master record was built from
    source_admission_id   INT UNIQUE,          -- UNIQUE: one admission can never feed two students
    source_matric_no      VARCHAR(30) NOT NULL,
    source_reg_number     VARCHAR(30),
    match_method     VARCHAR(20) NOT NULL
                     CHECK (match_method IN ('auto', 'steward', 'pending_review', 'unmatched')),
    match_score      NUMERIC(4,3)              -- name similarity of the accepted link, 0-1
);

CREATE TABLE dim_staff_master (
    staff_key        SERIAL PRIMARY KEY,
    staff_no         VARCHAR(30) UNIQUE NOT NULL,
    full_name        VARCHAR(150) NOT NULL,
    department_key   INT NOT NULL REFERENCES dim_department(department_key),
    designation      VARCHAR(100),
    gender           VARCHAR(10) CHECK (gender IN ('Male', 'Female')),
    source_staff_record_id INT UNIQUE NOT NULL  -- lineage: the HR record this master was built from
);

CREATE INDEX ON dim_student_master (department_key);
CREATE INDEX ON dim_staff_master (department_key);

-- ---------- Fact tables (what the dashboards query) ----------

CREATE TABLE fact_enrolment (
    enrolment_id     SERIAL PRIMARY KEY,
    student_key      INT NOT NULL REFERENCES dim_student_master(student_key),
    department_key   INT NOT NULL REFERENCES dim_department(department_key),
    session          VARCHAR(9) NOT NULL CHECK (session ~ '^\d{4}/\d{4}$'),
    status           VARCHAR(30) NOT NULL
);

CREATE TABLE fact_exam_results (
    result_id        SERIAL PRIMARY KEY,
    student_key      INT NOT NULL REFERENCES dim_student_master(student_key),
    course_code      VARCHAR(20) NOT NULL,
    score            NUMERIC(5,2) NOT NULL CHECK (score >= 0 AND score <= 100),
    session          VARCHAR(9) NOT NULL CHECK (session ~ '^\d{4}/\d{4}$'),
    semester         VARCHAR(10) NOT NULL CHECK (semester IN ('First', 'Second')),
    source_exam_record_id INT NOT NULL,
    UNIQUE (student_key, course_code, session, semester)   -- one result per course sitting
);

CREATE TABLE fact_finance (
    finance_id       SERIAL PRIMARY KEY,
    student_key      INT NOT NULL REFERENCES dim_student_master(student_key),
    amount_paid      NUMERIC(12,2) NOT NULL CHECK (amount_paid >= 0),
    fee_type         VARCHAR(50) NOT NULL,
    session          VARCHAR(9) NOT NULL CHECK (session ~ '^\d{4}/\d{4}$'),
    source_payment_id INT NOT NULL
);

CREATE TABLE fact_staffing (
    staffing_id      SERIAL PRIMARY KEY,
    staff_key        INT NOT NULL REFERENCES dim_staff_master(staff_key),
    department_key   INT NOT NULL REFERENCES dim_department(department_key),
    salary           NUMERIC(12,2) NOT NULL CHECK (salary >= 0),
    date_employed    DATE
);

CREATE TABLE fact_research_output (
    research_id      SERIAL PRIMARY KEY,
    staff_key        INT NOT NULL REFERENCES dim_staff_master(staff_key),
    title            VARCHAR(250),
    year             INT NOT NULL,
    funding_amount   NUMERIC(12,2) NOT NULL CHECK (funding_amount >= 0),
    source_research_id INT UNIQUE NOT NULL,
    match_method     VARCHAR(20) NOT NULL CHECK (match_method IN ('auto', 'steward')),
    match_score      NUMERIC(4,3)
);

-- The dashboards filter and group by these on every page view.
CREATE INDEX ON fact_enrolment (session);
CREATE INDEX ON fact_enrolment (student_key);
CREATE INDEX ON fact_enrolment (department_key);
CREATE INDEX ON fact_exam_results (session);
CREATE INDEX ON fact_finance (session);
CREATE INDEX ON fact_finance (student_key);
CREATE INDEX ON fact_staffing (staff_key);
CREATE INDEX ON fact_staffing (department_key);
CREATE INDEX ON fact_research_output (staff_key);
CREATE INDEX ON fact_research_output (year);

-- ---------- Governance: load tracking, data quality, matching ----------

-- One row per warehouse load; stats holds its counts (rows read, loaded,
-- rejected, and how every student/research record was matched).
CREATE TABLE etl_run (
    run_id           SERIAL PRIMARY KEY,
    started_at       TIMESTAMP NOT NULL DEFAULT NOW(),
    finished_at      TIMESTAMP,
    status           VARCHAR(20) NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    stats            JSONB
);

-- Every problem a load found in the source data. Kept per run, so the
-- number of open problems can be tracked from one load to the next.
CREATE TABLE dq_issue (
    issue_id         SERIAL PRIMARY KEY,
    run_id           INT NOT NULL REFERENCES etl_run(run_id) ON DELETE CASCADE,
    dataset          VARCHAR(50) NOT NULL,
    rule             VARCHAR(60) NOT NULL,
    severity         VARCHAR(10) NOT NULL CHECK (severity IN ('High', 'Medium', 'Low')),
    record_ref       VARCHAR(100),          -- e.g. 'src_examinations #812'
    detail           TEXT
);
CREATE INDEX ON dq_issue (run_id, record_ref);   -- per-load lists and per-student lookups

-- Records the ETL could not link with confidence. Rebuilt on every load;
-- a person resolves each one in the dashboard's Match Review page.
CREATE TABLE mdm_match_review (
    review_id        SERIAL PRIMARY KEY,
    run_id           INT NOT NULL REFERENCES etl_run(run_id) ON DELETE CASCADE,
    entity           VARCHAR(10) NOT NULL CHECK (entity IN ('student', 'staff')),
    source_table     VARCHAR(50) NOT NULL,
    source_key       VARCHAR(30) NOT NULL,  -- matric_no for students, research_id for staff
    source_name      VARCHAR(150) NOT NULL,
    source_context   TEXT,
    candidates       JSONB NOT NULL,        -- [{key, name, context, score}, ...]
    reason           TEXT NOT NULL,
    UNIQUE (entity, source_key)
);

-- A data steward's ruling on one review item. Unlike the review queue,
-- decisions survive reloads: the ETL applies them first on every run.
-- target_key NULL means "these records are NOT the same person".
CREATE TABLE mdm_match_decision (
    decision_id      SERIAL PRIMARY KEY,
    entity           VARCHAR(10) NOT NULL CHECK (entity IN ('student', 'staff')),
    source_key       VARCHAR(30) NOT NULL,
    target_key       VARCHAR(30),           -- admission_id for students, staff_record_id for staff
    decided_by       VARCHAR(255) NOT NULL,
    decided_at       TIMESTAMP NOT NULL DEFAULT NOW(),
    note             TEXT,
    UNIQUE (entity, source_key)
);

-- ---------- Governance: audit log ----------
-- Every ETL load and every manual change gets recorded here.
-- This is what turns "data governance" from a diagram into a
-- demoable, queryable thing at your defense.

CREATE TABLE audit_log (
    log_id           SERIAL PRIMARY KEY,
    table_name       VARCHAR(100) NOT NULL,
    action           VARCHAR(20) NOT NULL,     -- e.g. 'ETL_LOAD', 'LOGIN', 'MATCH_DECISION'
    changed_by       VARCHAR(100),
    changed_at       TIMESTAMP DEFAULT NOW(),
    row_count        INT,
    notes            TEXT
);
CREATE INDEX ON audit_log (changed_at);
