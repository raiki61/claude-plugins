// attention/workflows/my-turn-dig.js を、agent() などを偽物に替えて node で空回しする（設計 attention/docs/my-turn-workflow-design.md の 11）。
// 使い方: node tests/my-turn-dig-dry.mjs <case>   case は fixed・grow・same・skips・allot・map・schema・rests・dedup・quotes・prompts・refute・purpose・eyes・redig・ledger・lines・fixes。通れば <CASE>_OK を出す。
// 検査の本体は、共有の部品 tests/my_turn_dig_dry_fixtures.mjs と、役目ごとの部品 tests/my_turn_dig_dry_{tree,rests,stages}.mjs に分けてある（tests/layout.md の決まり 6）。
import { fails } from './my_turn_dig_dry_fixtures.mjs'
import { caseFixed, caseGrow, caseSame, caseAllot, caseSkips, caseSchema, caseMap } from './my_turn_dig_dry_tree.mjs'
import { caseRests, caseDedup } from './my_turn_dig_dry_rests.mjs'
import { caseQuotes, casePrompts, caseRefute, casePurpose, caseEyes, caseRedig, caseLedger, caseLines, caseFixes } from './my_turn_dig_dry_stages.mjs'

const CASES = { dedup: caseDedup, refute: caseRefute, fixed: caseFixed, grow: caseGrow, same: caseSame, allot: caseAllot, skips: caseSkips, schema: caseSchema, map: caseMap, rests: caseRests, quotes: caseQuotes, prompts: casePrompts,
  purpose: casePurpose, eyes: caseEyes, redig: caseRedig, ledger: caseLedger, lines: caseLines, fixes: caseFixes }
const name = process.argv[2]
if (!CASES[name]) { console.log(`使い方: node tests/my-turn-dig-dry.mjs <${Object.keys(CASES).join('|')}>`); process.exit(1) }
try { await CASES[name]() } catch (e) { fails.push(`${name}: 例外 ${e?.stack ?? e}`) }
if (fails.length) { console.log(fails.join('\n')); process.exit(1) }
console.log(`${name.toUpperCase()}_OK`)
