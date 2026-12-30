# Local benchmark protocol

This is an application benchmark, not a Nugen upload format. Reserve all ten cases for reporting. Develop on separate prompts. Never send expected values to the model. If you change prompts after viewing results, declare that set developmental and prepare fresh held-out cases.

For each model send only the system prompt and each case's prompt. Use the same decoding settings, one first attempt per case and no silent recovery. Report a separate repaired pass rate if desired. Normalise only ordering of maps, resources and transitions. Skip the cosmetic display name when scoring. A flow tuple is [resource, initial, list of FROM:action:TO]. Derive the expected state set from the initial state and edges. A capacity tuple is [resource, reference field, parent counter, release action]. Absence of an optional entry means the feature should be absent. Extra resources, fields, transitions or effects fail exact agreement.

For H01–H08 require a valid blueprint, exact fields, initial state, state set, transitions and capacity. For H09–H10 require only a clarification object with a meaningful nonempty message identifying the missing capability. Check the last two manually as well. Never give credit for a generic refusal on supported cases.

Report counts for JSON parsing /10, valid supported blueprints /8, exact semantics /8, appropriate clarification /2 and overall correct /10. For H05–H06 additionally run a one-unit dry run in a fresh local database. One child succeeds, second fails, release succeeds once, duplicate release fails, final counter equals one. Record behavioral success /2 separately. Failures of the generator count as failed cases. Report provider outages and unexecuted cases separately and withhold full comparison if incomplete.

Log model IDs, prompt version, case ID, attempt, error category, wall time and pass flags. Report median latency with sample count. Never invent values. Use one row per case so a reviewer can check disagreements. Ten cases give a demo, not proof of broad superiority.
