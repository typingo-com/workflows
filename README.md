# typingo-com/workflows

Sdílené **reusable workflows** pro aplikace v organizaci. Aplikace si drží jen
trigger a vstupy; logika žije tady na jednom místě a verzuje se tagem.

## `production.yml` — build + deploy + cleanup

Postaví produkční obraz, pushne ho do registry, bumpne referenci na obraz
v manifestech infrastruktury a uklidí staré tagy.

```yaml
name: Production

on:
  release:
    types: [published]

concurrency:
  group: production-release
  cancel-in-progress: false

jobs:
  deploy:
    uses: typingo-com/workflows/.github/workflows/production.yml@v2
    with:
      image_name: stopky
    secrets:
      DIGITAL_OCEAN_TOKEN: ${{ secrets.DIGITAL_OCEAN_TOKEN }}
      INFRASTRUCTURE_REPO_PAT: ${{ secrets.INFRASTRUCTURE_REPO_PAT }}
```

### Vstupy

| vstup | povinný | default | k čemu |
|---|---|---|---|
| `image_name` | ano | — | jméno obrazu v registry (`stopky`) |
| `registry` | ne | `registry.digitalocean.com/mesour` | registry včetně namespace |
| `infra_repo` | ne | `typingo-com/infrastructure` | repo s manifesty |
| `infra_ref` | ne | `main` | branch v infra repu |
| `dockerfile` | ne | `.infrastructure/Dockerfile` | cesta k Dockerfile |
| `build_target` | ne | `production` | stage v Dockerfile |
| `keep_tags` | ne | `3` | kolik verzovaných tagů nechat v registry |
| `exclude_paths` | ne | `-staging/` | regex na cestu manifestu, který release nebumpuje (staging běží na buildu z `main`); prázdné = bumpnout vše |

### Secrets

Předávají se **explicitně**, ne `secrets: inherit` — sdílené workflow má vidět
jen to, co potřebuje.

| secret | k čemu |
|---|---|
| `DIGITAL_OCEAN_TOKEN` | login do registry a mazání starých tagů |
| `INFRASTRUCTURE_REPO_PAT` | zápis do infra repa |
| `COMPOSER_TOKEN` | nepovinný (od `v2`); čtení privátních composer balíčků při buildu |

### Privátní composer balíčky

Volající předá navíc `COMPOSER_TOKEN: ${{ secrets.COMPOSER_TOKEN }}` a Dockerfile
si přihlášení připojí jen na dobu instalace:

```dockerfile
RUN --mount=type=secret,id=composer_auth \
    export COMPOSER_AUTH="$(cat /run/secrets/composer_auth 2>/dev/null || true)"; \
    composer install --no-dev --no-scripts --no-autoloader --prefer-dist --no-interaction
```

Token se nedostane do vrstev ani do historie obrazu. Aplikace bez privátních
balíčků nemění nic: bez tokenu je secret prázdný.

### Co workflow předpokládá na straně aplikace

- Dockerfile má stage `production` a přijímá `--build-arg APP_VERSION`.
- Aplikace tu hodnotu vystavuje na `/healthz` (užitečné pro odpověď na otázku
  „co doopravdy běží" — jeden `curl` místo hádání).
- V infra repu existuje aspoň jeden manifest, který obraz referencuje. Když ne,
  deploy **selže** místo aby mlčky přepsal nepoužívaný soubor.

## Akce pro CI bez Dockeru

Composite akce pro PHP projekty, které v CI běží přímo na runneru (`shivammathur/setup-php`).

| akce | vstupy | co dělá |
|---|---|---|
| `php-composer` | `composer-token` (nepovinný) | `composer install` s cache stažených archivů |
| `upload-artifacts` | `log-dir` (povinný), `name` (výchozí `build-logs`) | uloží logy jako artefakt na 5 dní |

```yaml
- name: Composer
  uses: typingo-com/workflows/.github/actions/php-composer@v2
  with:
    composer-token: ${{ secrets.COMPOSER_TOKEN }} # jen s privátními balíčky

- name: Upload Artifacts
  if: failure()
  uses: typingo-com/workflows/.github/actions/upload-artifacts@v2
  with:
    log-dir: ./log
```

Token zná jen instalační krok, nezapisuje se na disk ani do cache. V matici dej
každému jobu jiné `name`, jinak se artefakty přebijí.

## Verzování

Volej na tag, ne na branch:

```yaml
uses: typingo-com/workflows/.github/workflows/production.yml@v2   # ✅
uses: typingo-com/workflows/.github/workflows/production.yml@main # ❌
```

Chyba ve sdíleném workflow položí všechny aplikace naráz. Tag `v1` se posouvá
vědomě, až je změna vyzkoušená na jedné aplikaci.

- `v2`: `production.yml` má nepovinný secret `COMPOSER_TOKEN`, jinak je shodné
  s `v1`; kdo privátní balíčky nemá, přecházet nemusí. Nové akce
  `php-composer` a `upload-artifacts`.

## Proč to takhle vzniklo

Z incidentu 14. 8. 2026 ve stopkách: release prošel zeleně a produkce běžela
tři vydání starý obraz. Sešly se dvě věci, které jsou tu obě opravené:

1. **`sed` mířil na jednu napevno zadanou cestu** k manifestu (v kódu u ní
   visel `# TODO: ověř finální cestu`). Nově se hledají všechny manifesty
   s referencí na obraz a **nula nálezů deploy položí**; po přepisu se
   kontroluje, že nezbyla reference na jinou verzi.
2. **Cleanup mazal tagy podle pořadí**, bez ohledu na to, jestli na ně něco
   ukazuje. Smazal tag, na kterém cluster stál — a tím zablokoval nejen nasazení
   nové verze, ale i reconcile a rollback té staré. Nově se referencované tagy
   nemažou, ať jsou jakkoli staré.

Duplikace byla součást problému: tatáž vada leží v každé kopii zvlášť a nikdo
neví, které jsou opravené. Proto tohle repo.
