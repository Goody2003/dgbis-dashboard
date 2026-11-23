-- ============================================================
-- 01_create_source_tables.sql
-- These five tables simulate the fragmented legacy systems
-- described in Chapter 1: each department kept its own records,
-- with its own ID scheme, no shared model between them.
-- No two systems share a student or staff ID; what they do share is a
-- few ordinary facts about the person (department, date of birth),
-- which is what the ETL's record matching blocks on.
-- Run this FIRST.
-- ============================================================

DROP TABLE IF EXISTS src_admissions CASCADE;
DROP TABLE IF EXISTS src_examinations CASCADE;
DROP TABLE IF EXISTS src_finance CASCADE;
DROP TABLE IF EXISTS src_hr_staff CASCADE;
DROP TABLE IF EXISTS src_research CASCADE;

-- Registry's own system
CREATE TABLE src_admissions (
    admission_id     SERIAL PRIMARY KEY,
    applicant_name   VARCHAR(150) NOT NULL,
    department       VARCHAR(100),
    admission_year   INT,
    email            VARCHAR(150),
    status           VARCHAR(30),
    gender           VARCHAR(10),
    date_of_birth    DATE
);

-- Exams office's own system (uses matric_no, not admission_id)
CREATE TABLE src_examinations (
    exam_record_id   SERIAL PRIMARY KEY,
    student_name     VARCHAR(150) NOT NULL,   -- deliberately re-typed, may not match admissions spelling
    matric_no        VARCHAR(30),
    date_of_birth    DATE,                    -- from the student's bio-data form; occasionally mis-keyed
    course_code      VARCHAR(20),
    score            NUMERIC(5,2),
    session          VARCHAR(9),              -- e.g. '2023/2024'
    semester         VARCHAR(10)
);

-- Bursary's own system (uses reg_number, yet another ID scheme)
CREATE TABLE src_finance (
    payment_id       SERIAL PRIMARY KEY,
    student_name     VARCHAR(150) NOT NULL,
    reg_number       VARCHAR(30),
    amount_paid      NUMERIC(12,2),
    fee_type         VARCHAR(50),
    session          VARCHAR(9)
);

-- HR's own system
CREATE TABLE src_hr_staff (
    staff_record_id  SERIAL PRIMARY KEY,
    staff_name       VARCHAR(150) NOT NULL,
    department       VARCHAR(100),
    designation      VARCHAR(100),
    salary           NUMERIC(12,2),
    date_employed    DATE,
    gender           VARCHAR(10)
);

-- Directorate of Research's own system
CREATE TABLE src_research (
    research_id      SERIAL PRIMARY KEY,
    staff_name       VARCHAR(150) NOT NULL,
    department       VARCHAR(100),            -- researcher's affiliation as recorded by the research office
    title            VARCHAR(250),
    year             INT,
    funding_amount   NUMERIC(12,2)
);

-- The Student Profile page looks a student up in each source system.
CREATE INDEX ON src_examinations (matric_no);
CREATE INDEX ON src_finance (reg_number);
