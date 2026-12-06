---
title: "Course One scaffold — The Craft of Knowledge: Foundations"
status: draft
class: spec
library: courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/
created: 2026-12-01
last_updated: 2026-12-06
promoted_from: zz/course-one-scaffold.md
derived_from:
  - zz/course-scaffold-template.md
related_to:
  - courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/course-one-foundations.md
  - courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/course-one-week-one-lessons.md
---

# Course One scaffold — The Craft of Knowledge: Foundations

> **Headnote (2026-12-06, moved):** Moved from `zz/course-one-scaffold.md` into the Course Library (CTO, 2026-12-06), with its source material beside it; the `content:` pointers below are relative to this directory and still resolve unchanged. Front matter added; the YAML block and modules are untouched. Core pins a copy as a test fixture (`app/earthlab/contour_shapes/examples/course-one-scaffold.md`): its sync source path must change to this file, and a re-sync will carry the front matter (the parser reads the YAML fence and `## Module:` sections, so it is ignored). Earlier Headnotes below name `zz/` paths as they were.


> **Headnote (2026-12-01):** First instance of `zz/course-scaffold-template.md`, drafted in an interview with the CTO. Content is pointed to, not copied: it stays in `zz/course-one-foundations.md` (section numbers below). Module summaries, audiences and expectations are first drafts written from that document for the CTO to correct. The title is the working title (the foundations doc lists the final title as an open decision). Learners are out of this scaffold, by decision.

> **Headnote (2026-12-01, later):** `ok_empty` renamed `ignored`, to match the Draft Room's Ignore toggle (`craft_ignored_dimensions`); the CTO agreed. Earlier records (the handoff, the checkpoint) still say `ok_empty`.

> **Headnote (2026-12-03):** Aligned with the proposed `education.course` 0.2.0 / `education.module` 0.1.0 (`puddlejump/reference/contour/_proposed/education-course-0.2.0/`). Outcomes are `learning_objectives` (they were wrongly called `expectations` in the modules); `expectations` now means participation commitments, and the two course-level ones are the CTO's words from the Knowledge training. The course-level `summary` and `learning_objectives` are first drafts from the Description, for the CTO to correct. `span_weeks` became `span`; hours are author-set. The core parser (`provisioning.py`) still reads the old keys until it reads the Shape from the bundle, so this file will show unknown-key findings if applied before then.

```yaml
shape: Course
template: null
title: "The Craft of Knowledge — Course One: Foundations"
sponsor: group:mindful-brilliance
steward: submitter
delivery: self-guided
format: hybrid
summary: Four self-paced modules on recognizing, shaping, discerning and cultivating knowledge, with a closing Zoom gathering.
span: {amount: 4, unit: week}
estimated_total_course_hours: 9.25      # four 2-hour modules plus the 75-minute Zoom; author-set
estimated_effort_hours_per_week: 2      # sum of module effort_hours (8) over 4 weeks; author-set
learning_objectives:
  - Likely able to recognize ordinary expression and observation as raw knowledge matter.
  - Likely able to cultivate reusable patterns from particular instances.
  - Likely able to exercise discernment about evidence, authority and when to abstain.
  - Likely to bring one small piece of knowledge to an accepted, usable form.
expectations:
  - All material is optional.
  - Assignments handed in by review time are reviewed and commented on by the instructor.
status: draft
ignored: [template]

cohort:
  capacity: 10
  fee: 0
  start: unset

gathering:
  week: 4
  minutes: 75
  mode: zoom
  scheduled_at: unset

extras: {}
```

## Description

Learn to recognize ordinary human expression and observations as raw knowledge matter, cultivate reusable patterns, exercise discernment, and bring a small piece of knowledge to accepted, usable form.

## Module: Recognize — Dancing Backwards

```yaml
summary: What makes a natural, spoken way of working possible, and what is actually contained in our ordinary expressions.
audience: Anyone who works with ideas, notes or records; no programming needed.
learning_objectives:
  - Likely able to tell an expression from evidence, an intention and an authorization.
  - Likely able to mark nouns, actions, quantities, times and conjectures in a spoken note.
  - Likely to leave with annotated Seeds and a small personal harvest.
span: 1 week
effort_hours: 2
content: course-one-foundations.md#5-week-one--recognize-dancing-backwards
```

## Module: Shape — The Contours of Knowledge

```yaml
summary: What repeats in our knowledge, and how to cultivate patterns rather than reinvent them each time.
audience: Learners who finished Recognize.
learning_objectives:
  - Likely able to tell a reusable pattern from a particular instance.
  - Likely able to describe a thing, an action and a decision in terms of their expected parts.
  - Likely to start a personal glossary and data dictionary.
span: 1 week
effort_hours: 2
content: course-one-foundations.md#6-week-two--shape-the-contours-of-knowledge
```

## Module: Discern — Under the Hood

```yaml
summary: How far we have actually come, and what it takes to make this work; how to frame a decision and say what evidence is missing.
audience: Learners who finished Shape; technical depth is optional and marked.
learning_objectives:
  - Likely able to frame a bounded decision and name its evidence, its authority and when to abstain.
  - Likely able to say which kind of intelligence a question needs, and why.
  - Likely to leave with a decision card and a traceable example.
span: 1 week
effort_hours: 2
content: course-one-foundations.md#7-week-three--discern-under-the-hood
```

## Module: Cultivate — From Raw to Fruition

```yaml
summary: How knowledge becomes accepted, useful and appropriately tended, ending in a personal capstone and a shared gathering.
audience: Learners who finished Discern.
learning_objectives:
  - Likely able to carry one small knowledge unit from raw expression to an accepted, usable form, with its provenance.
  - Likely able to say what remains provisional.
  - Likely to share the capstone in the closing gathering, with consent.
span: 1 week
effort_hours: 2
content: course-one-foundations.md#8-week-four--cultivate-from-raw-to-fruition
```
