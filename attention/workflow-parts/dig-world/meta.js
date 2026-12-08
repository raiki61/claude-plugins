export const meta = {
  name: 'dig-world',
  description: "World's solution for one PR: restate each request line as a problem class, find how dependencies, products and standards solve it, and compare the PR's means with each",
  whenToUse: 'Only when the user typed /attention:check-world, which builds the args with steps-prep.py and passes them unchanged. Never start it on your own; a start without its caller value stops before any agent',
  phases: [
    { title: 'Restate', detail: 'one agent restates every request line as a problem class without the means; code and a second model check for leaked means (up to 3 rounds; a line left with only a soft leak is compared with a mark)' },
    { title: 'Search', detail: 'per class: one agent searches dependencies, products and standards on the web (up to 3 rounds); one agent runs the excerpt re-fetch script; a blind eye draws the general structure' },
    { title: 'Compare', detail: "per class: one agent compares the PR's means with every row, at the row's own layer" },
  ],
}
