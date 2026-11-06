# Knowledge Base Sources and Provenance

Every academic record in `courses.json` and `rules.json` cites one of the sources below by `source_id`. Last full verification pass: **2026-11-06**.

## Official sources

| Source ID | Document | URL | Used for |
|---|---|---|---|
| `SRC-CSE-CURRICULUM` | IIT Patna Academics: B.Tech CSE revised syllabus (semester-wise course tables and detailed syllabi) | https://academics.iitp.ac.in/revised_syllabus/B.TECH-CSE/sem-1/CSE.html | Course codes, titles, L-T-P, credits, semester, syllabus topics and objectives |
| `SRC-BTECH-ORDINANCE` | IIT Patna B.Tech Ordinances and Regulations (2019 onwards) | https://academics.iitp.ac.in/images/regulation/B.Tech_Ordinance_2019_onwards.pdf | Academic rules (clauses 4.1, 8.4(a), 12.1(a), 19.1(c)) |

## Verification status meanings

| Status | Meaning |
|---|---|
| `verified` | Code, title, credits, semester and syllabus summary were all checked against the official source. |
| `partially_verified` | Code, title and credits were checked, but some fields (usually description and objectives) could not be extracted reliably and are left empty. |
| `unverified` | No official source confirms the record. Such records must never drive academic decisions. |

`credits_verified: true` is allowed only when the credit value was read directly from the official course table. The validator rejects any record that claims verified credits without a verified source.

## What is LearnMate-derived (not official)

- **Course category** (`core`): inferred from the course being listed by name in the semester table, not an official IITP label.
- **Descriptions and learning objectives**: paraphrased summaries of the official syllabus, not verbatim text.
- **Skill mappings** (`skills_covered`) and the whole of `skills.json`: LearnMate's own taxonomy, derived from syllabus topics.
- **Department** for MA and HS courses: inferred from the course-code prefix.

## Known gaps and source inconsistencies

1. **No prerequisites are published.** The CSE curriculum page has no prerequisite field for any CS course, so every course is recorded with `prerequisites: []` and `prerequisites_status: "not_stated_in_source"`. This means *unknown*, not *none*.
2. **Batch applicability is unstated.** The page does not say which admission batch the revised curriculum applies to.
3. **Mismatched syllabus headings on the source page:**
   - MA1201's detailed syllabus is headed "Calculus and Linear Algebra" although its content is probability, statistics and ODEs.
   - CS1201's detailed syllabus is headed "Foundations of Programming" although its content is data structures.
   - An "English for Professionals" syllabus block appears under the IK1201 entry, so HS1101's description is left empty.
   - In each case the course-table title is treated as authoritative.
4. **Semester 2 total row does not add up.** The stated total (15-2-13, 23.5 credits) does not match the column sums of the listed courses (15-3-9, 22.5 credits).
5. **Partial syllabi.** Detailed syllabi for CS1101, MA1101 and HS1101 were not reliably extracted; those records are `partially_verified`.
6. **Credit-scale mismatch with the ordinance.** Ordinance clause 8.4(b) sets 30-50 credits per semester, but the revised curriculum's semester totals are about 21-23.5. That rule is excluded from `rules.json` until its applicability is confirmed.

## Re-verification checklist

When the curriculum or ordinance is updated:

1. Re-open each source URL and compare course tables field by field.
2. Update `last_verified` only for records actually re-checked.
3. Run `python scripts/kb_report.py` and `pytest` and resolve every error.
4. Record any new inconsistency in the section above.
