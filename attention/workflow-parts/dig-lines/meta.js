export const meta = {
  name: 'dig-lines',
  description: "Request lines for one PR: the mechanisms it builds with the premise each compensates for, and its purpose and means. The input of the world dig when no earlier record has them",
  whenToUse: 'Only when the user typed /attention:check-world and no record at the current head has the request lines; the skill builds the args with steps-prep.py and passes them unchanged. Never start it on your own; a start without its caller value stops before any agent',
  phases: [
    { title: 'Purpose', detail: 'one agent writes the purpose without the means, and the means; asked once more if a word of the means is left in the purpose' },
    { title: 'Lines', detail: 'one agent writes each mechanism the PR builds and the premise it compensates for' },
  ],
}
