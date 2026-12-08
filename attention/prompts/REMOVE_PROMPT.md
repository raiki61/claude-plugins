---
vars:
  prFiles: text
  structure: text
  purpose: text      # the purpose stage's sentence, or "(not available)"
  lines: text        # stage 0 line counts by file class
  smallest: list     # W2's design from the purpose alone: "<id>: <element> (adds: ...; removes: ...)", or one line saying why there is none
  items: list        # one item per ledger item routed to a draft or the report: "<id> [<findingKind>; <route>]: <claim> | <locations>"
  fixes: list        # the fix options that stood: "<id>: <fix> | <finding ids>"
---
{{prFiles}}

Structure of the system:
{{structure}}

Purpose of this PR: {{purpose}}
Added and deleted lines by file class (counted by the prep stage): {{lines}}

The smallest solution, drawn by a blind reader from the purpose alone (it saw neither the diff nor the PR):
{{smallest|bullets}}

Findings that will be shown (id [kind; route]: finding | locations):
{{items|bullets}}

Fix options on them (id: fix | finding ids):
{{fixes|bullets}}

This is the last look over the whole PR, for what could go as a whole. The findings above were found by reading what the PR has, so they lean toward adding to it: a line in a list, one more check, one more test.

1. removable: Put the PR beside the smallest solution. List each part of the PR that the smallest solution does not have and that could go while the purpose stays met: a file, a mechanism, an option or flag, a test, a comment or a document. Name the biggest whole that can go (a whole file or mechanism, not its lines one by one). For each: what (the part), kind, at (the files and lines, "path:line" comma-separated), why (why the purpose is met without it, citing the element of the smallest solution or the PR line it rests on), lines (about how many lines go with it) and moots (the finding ids above that are no longer needed if it goes, comma-separated, or empty). If the smallest solution was not drawn, judge from the purpose alone. If nothing can go, return no entries.
2. patches: The findings above whose fix patches one symptom or one incident (a special case, a workaround branch, a regression test that replays only that incident) instead of changing the design that let it happen. For each: id, why, and in cause the design whose change would make the whole kind of incident impossible.
3. growth: Suppose every finding above is fixed as its fix options say (a finding with no fix option, as its claim implies). Count growthLines (about how many lines the PR gains, negative when it loses) and growthMechanisms (how many mechanisms, files, options, checks or tests it gains, negative when it loses), and set growthDirection to "grows", "shrinks" or "flat". In growthWhy, name the findings that make it grow.
