# Community question desk

Use a separate project ID per editorial desk. Run the following commands with
`ai-ops community --topic-id ID`. The ledger uses the same private data
directory and pending-candidate workflow as `ai-ops news`.

1. `register NAME HOMEPAGE RULES THEME KEYWORDS MATERIAL --github-repo OWNER/REPO`
   records the official entry point, participation rules, comma-separated
   interests and available case material. The author handles membership.
2. `scan NAME` reads up to 100 open issues labeled **question** from the public
   GitHub API. A failed fetch exits nonzero and remains visible in recommendations
   until a successful scan. `manual NAME LOCAL_REF REDACTED_SUMMARY TIMESTAMP SCOPE`
   records an author-supplied group question. Use an offset-aware timestamp.
3. `recommend` returns up to three matching questions per UTC day, including
   original source, date, matching keywords and relevant material. No matches
   returns an empty list. Open the original post and answer in person.
4. `log QUESTION answered RECEIPT` records a public reply link or a manual
   receipt. Other events are skipped, follow-up, reader-question (an unsolicited
   follow-up from a new reader), and reader-source (the reader's own attribution).
5. `propose THEME TITLE` groups linked questions in one pending project topic.
   `trace CANDIDATE` returns sources, usage limits and actual interactions.
6. `weekly YYYY-MM-DD` reports the containing UTC week. Supply an observed
   `--wechat-new` count separately. Review three actual answers and one
   reproducible article after the first week. Only record interactions that occurred.
