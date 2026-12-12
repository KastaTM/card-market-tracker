# Source registry

Every data source is registered here before an adapter is built, per [context §10](../context.md#10-source-policy). Use [`TEMPLATE.md`](TEMPLATE.md), one file per source (`<source-id>.md`). Official APIs and feeds are preferred; no CAPTCHA solving, login automation or bypassing of access controls. A source that blocks access is `DISABLED`, not worked around.

| Source | Type | Access method | Verdict | Status |
|---|---|---|---|---|
| [TCGdex](tcgdex.md) | catalog | official API | ALLOWED | DISABLED |
| [Curated sealed catalog](curated-sealed.md) | catalog | local curated files | ALLOWED | DISABLED |
| [Pokémon TCG API](pokemontcg-io.md) | catalog | official API | RESTRICTED | DISABLED |
| [pokemon.com / pokemon.es card database](pokemon-com-card-database.md) | catalog | HTML | REJECTED | DISABLED |
| [Cardmarket product catalog](cardmarket-catalog.md) | catalog | official API (closed) | RESTRICTED | DISABLED |
| [TCGCSV (TCGplayer mirror)](tcgcsv.md) | catalog | public feed | RESTRICTED | DISABLED |
| [TCGdex card pricing](tcgdex-market.md) | market | official API | RESTRICTED | DISABLED |
| [Cardmarket price guide files](cardmarket-price-guide.md) | market | public download file | RESTRICTED | DISABLED |
| [Pokémon TCG API card prices](pokemontcg-io-market.md) | market | official API | REJECTED | DISABLED |
| [PokemonPriceTracker API](pokemonpricetracker.md) | market | official API (key) | RESTRICTED | DISABLED |
| [CardTrader marketplace API](cardtrader.md) | marketplace | official API (token) | RESTRICTED | DISABLED |
| [JustTCG API](justtcg.md) | market | official API (key) | REJECTED | DISABLED |
| [Scrydex API](scrydex.md) | market | official API (paid) | REJECTED | DISABLED |
| [PriceCharting API](pricecharting.md) | market | official API (paid) | REJECTED | DISABLED |
