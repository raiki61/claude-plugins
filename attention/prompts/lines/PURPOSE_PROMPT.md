---
vars:
  files: text     # the file list and the read-only rules, laid out by the script (FILES)
  leaked: list    # words of the means found in purpose on the first ask; empty on the first ask
---
{{files}}

Read the PR conversation first, then the diff file.

1. purpose: In one sentence, what this PR is for, with every means taken out: the outcome a person wants, not how this PR gets it. Take it from the PR body and the issue it closes before reading the diff.
2. means: Each means this PR chose, one item each, copied as the PR words it (a tool, a mechanism, a file layout, a check, a name scheme). Copy the words; do not reword them.
No word of the means above may appear in purpose.
{{#if leaked}}

On the first ask these words of the means appeared in purpose: {{leaked|join:", "}}. Rewrite purpose without them; keep means as they were unless they were wrong.
{{/if}}
