export const meta = {
  name: 'my-turn-dig',
  description: 'Dig the /my-turn-deep question tree for one PR (steps 6-15 of the earlier /my-turn) and return the report materials',
  whenToUse: 'Only when the user typed /attention:my-turn-deep, which calls it after its steps 1-5 with the args it builds. Never start it on your own, and /attention:my-turn does not call it',
  phases: [
    { title: 'Purpose', detail: 'stage 1: purpose with the means taken out, the means, the kind sentence and the PR claims' },
    { title: 'Structure', detail: 'stage 2 (W1): structure, mechanisms and premises, self-made parts, standards' },
    { title: 'Compare', detail: 'stage 3 (W2) blind general structure and design from zero, stage 4 (W3) compare, stage 5 (W4) code smells and lens eyes' },
    { title: 'Dig', detail: 'stages 6-9: roots, W6 one agent per node, code merges exact repeats and W7 the rest, W8 gap check until two dry rounds, one redig of unverified leaves' },
    { title: 'Quotes', detail: 'stage 10: one agent runs my-turn-prep.py --quotes; evidence whose quote is not on its line is dropped' },
    { title: 'Refute', detail: 'stages 11-12: the ledger of findings (code), two refuters per finding, "fine" leaf and smell answer' },
    { title: 'Lines', detail: 'stage 13: one agent labels every finding and routes it (draft, report, fold, drop); code checks the routes' },
    { title: 'Fix options', detail: 'stages 14-15: W9 fix options on the finding ids, one refuter per fix and group' },
    { title: 'Remove', detail: 'last stage: one agent puts the PR beside the smallest solution W2 drew from the purpose alone, lists what could go as a whole, the findings that patch a symptom, and whether fixing every finding grows the PR' },
  ],
}
