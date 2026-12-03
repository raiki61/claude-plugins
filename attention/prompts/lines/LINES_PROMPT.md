---
vars:
  files: text     # the file list and the read-only rules, laid out by the script (FILES)
---
{{files}}

Read the whole diff file and the code around it.

1. mechanisms: Each mechanism this PR builds in one sentence, and the premise it compensates for (what breaks without it: human hands, an agreement kept elsewhere, an outside tool's behaviour), in the form "builds X; it is needed because Y does not have Z". Include every check and test mechanism the PR adds. Put the mechanism in mechanism and the premise in premise.
2. noParts: true when no mechanism can be named (a version number bump only and the like); then give noPartsReason, and mechanisms may be empty. Otherwise false, with noPartsReason empty.
