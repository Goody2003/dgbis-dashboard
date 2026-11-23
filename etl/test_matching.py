"""
test_matching.py -- checks the record-linking rules in load_warehouse.py.

Run: python etl/test_matching.py   (no database needed)
"""

from datetime import date

import pandas as pd

from load_warehouse import match_research, match_students

D1, D2 = date(2004, 3, 9), date(2003, 11, 21)
CS = "Computer Science"


def admissions(*rows):
    return pd.DataFrame(rows, columns=["admission_id", "applicant_name", "department",
                                       "date_of_birth", "admission_year", "gender"])


def students(*rows):
    return pd.DataFrame(rows, columns=["matric_no", "student_name", "department",
                                       "date_of_birth", "admission_year"])


def methods(links):
    return {k: (m, target) for k, (m, target, _) in links.items()}


# Two Treasures in one department, different birthdays: each gets their own record.
links, reviews = match_students(
    students(("2022/0001", "Treasure Okafor", CS, D1, 2022), ("2022/0002", "Treasure Okafor", CS, D2, 2022)),
    admissions((11, "Treasure Okafor", CS, D2, 2022, "Female"), (10, "Treasure Okafor", CS, D1, 2022, "Female")),
    {},
)
assert methods(links) == {"2022/0001": ("auto", 10), "2022/0002": ("auto", 11)}, links
assert reviews == []

# Same name, department AND birthday: genuinely ambiguous, so neither is guessed.
links, reviews = match_students(
    students(("2022/0001", "Treasure Okafor", CS, D1, 2022)),
    admissions((10, "Treasure Okafor", CS, D1, 2022, "Female"), (11, "Treasure Okafor", CS, D1, 2022, "Female")),
    {},
)
assert methods(links) == {"2022/0001": ("review", None)}, links
assert [r["source_key"] for r in reviews] == ["2022/0001"] and len(reviews[0]["candidates"]) == 2

# A re-typed surname still links when it's the only plausible candidate.
links, _ = match_students(
    students(("2022/0001", "Treasure Okafro", CS, D1, 2022)),
    admissions((10, "Treasure Okafor", CS, D1, 2022, "Female"), (11, "Musa Bello", CS, D1, 2022, "Male")),
    {},
)
assert methods(links) == {"2022/0001": ("auto", 10)}, links

# Mis-keyed birthday: falls back to department + intake year...
links, _ = match_students(
    students(("2022/0001", "Treasure Okafor", CS, D2, 2022)),
    admissions((10, "Treasure Okafor", CS, D1, 2022, "Female")),
    {},
)
assert methods(links) == {"2022/0001": ("auto", 10)}, links
# ...but not if that year has a namesake to confuse it with.
links, _ = match_students(
    students(("2022/0001", "Treasure Okafor", CS, D2, 2022)),
    admissions((10, "Treasure Okafor", CS, D1, 2022, "Female"),
               (11, "Treasure Okafor", CS, date(2004, 7, 1), 2022, "Female")),
    {},
)
assert methods(links) == {"2022/0001": ("review", None)}, links

# Two student records claiming one admission record: neither gets it.
links, reviews = match_students(
    students(("2022/0001", "Treasure Okafor", CS, D1, 2022), ("2022/0002", "Treasure Okafor", CS, D1, 2022)),
    admissions((10, "Treasure Okafor", CS, D1, 2022, "Female")),
    {},
)
assert methods(links) == {"2022/0001": ("review", None), "2022/0002": ("review", None)}, links
assert len(reviews) == 2

# A steward's decision wins, and the admission it took is off the table for others.
links, _ = match_students(
    students(("2022/0001", "Treasure Okafor", CS, D1, 2022), ("2022/0002", "Treasure Okafor", CS, D1, 2022)),
    admissions((10, "Treasure Okafor", CS, D1, 2022, "Female"), (11, "Treasure Okafor", CS, D1, 2022, "Female")),
    {"2022/0002": 10},
)
assert methods(links) == {"2022/0001": ("auto", 11), "2022/0002": ("steward", 10)}, links

# Staff: namesakes in one department go to review; a department tells them apart.
hr = pd.DataFrame([(1, "Emeka Eze", CS, "Lecturer I"), (2, "Emeka Eze", CS, "Professor"),
                   (3, "Emeka Eze", "Physics", "Lecturer II")],
                  columns=["staff_record_id", "staff_name", "department", "designation"])
research = pd.DataFrame([(100, "Emeka Eze", CS), (101, "Emeka Eze", "Physics"), (102, "Emeka Eze", None)],
                        columns=["research_id", "staff_name", "department"])
links, reviews = match_research(research, hr, {"102": 2})
assert methods(links) == {100: ("review", None), 101: ("auto", 3), 102: ("steward", 2)}, links
assert [r["source_key"] for r in reviews] == ["100"]

# Names no system vouched for are tidied, not re-spelled.
from load_warehouse import tidy_name
assert tidy_name("  treasure   OKAFOR ") == "Treasure Okafor"

print("All matching checks passed.")
