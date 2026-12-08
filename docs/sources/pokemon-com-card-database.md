# Official Pokémon TCG card database, pokemon.com / pokemon.es (`pokemon-com-card-database`)

Fields per [context §10](../context.md#10-source-policy); Verdict from [§14.1](../context.md#141-project-skills) (`cmt-source-assessment`), Health status from [§6.6](../context.md#66-observability-from-phase-0).

| Field | Value |
|---|---|
| Type | catalog |
| Access method | HTML (no API or feed found) |
| Terms of service notes | <https://www.pokemon.com/us/terms-of-use> (last updated 2023-06-15, checked 2026-12-08). §5 prohibits "unauthorized third-party software (e.g. bots, mods, hacks, and scripts)", to "Download quantities of content to a database for any reason", to "Develop functionally similar products or services", and use "for commercial purposes"; content is "for personal, noncommercial home use only". §3: policy "to decline use of our trademarks and copyrights". |
| robots.txt status | <https://www.pokemon.com/robots.txt> returned HTTP 404 on 2026-12-08. Irrelevant in practice: the ToS forbid the use. |
| Rate limit | n/a |
| Polling interval | n/a |
| Owner module | none |
| Verdict | REJECTED |
| Health status | DISABLED (no adapter yet) |

## Notes
- **Licence:** proprietary (© The Pokémon Company); no open licence. ToS explicitly forbid bots/scripts and downloading content into a database.
- **Coverage observed:** Spanish card database at <https://www.pokemon.com/es/jcc-pokemon/cartas-pokemon> lists expansion groups from EX to Megaevolución. Card numbers not visible in the fetched page (JS-rendered — **not verified**). No sealed products. No JP (JP is a separate site, not checked).
- **Allowed use:** a human (the Owner) may look up individual cards manually to resolve a candidate product. No automated access.
