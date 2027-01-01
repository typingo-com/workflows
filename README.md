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
    uses: typingo-com/workflows/.github/workflows/production.yml@v3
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
| `pentest_app` | ne | — | od `v3`: slug aplikace v Pentestu; prázdné = verze se nehlásí |

### Secrets

Předávají se **explicitně**, ne `secrets: inherit` — sdílené workflow má vidět
jen to, co potřebuje.

| secret | k čemu |
|---|---|
| `DIGITAL_OCEAN_TOKEN` | login do registry a mazání starých tagů |
| `INFRASTRUCTURE_REPO_PAT` | zápis do infra repa |
| `PENTEST_TOKEN` | nepovinný (od `v3`); hlášení verzí do Pentestu |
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

### PHP i Python

Workflow na jazyku nezávisí: staví Dockerfile aplikace. Pythoní aplikace ho
volají stejně jako PHP. Zámek závislostí (`uv.lock`, `composer.lock`) patří do
repa a do obrazu se instaluje z něj, jinak každý build může přinést jiné verze
balíčků.

## Akce pro CI bez Dockeru

Composite akce pro PHP projekty, které v CI běží přímo na runneru (`shivammathur/setup-php`).

| akce | vstupy | co dělá |
|---|---|---|
| `php-composer` | `composer-token` (nepovinný) | `composer install` s cache stažených archivů |
| `upload-artifacts` | `log-dir` (povinný), `name` (výchozí `build-logs`) | uloží logy jako artefakt na 5 dní |

```yaml
- name: Composer
  uses: typingo-com/workflows/.github/actions/php-composer@v3
  with:
    composer-token: ${{ secrets.COMPOSER_TOKEN }} # jen s privátními balíčky

- name: Upload Artifacts
  if: failure()
  uses: typingo-com/workflows/.github/actions/upload-artifacts@v3
  with:
    log-dir: ./log
```

Token zná jen instalační krok, nezapisuje se na disk ani do cache. V matici dej
každému jobu jiné `name`, jinak se artefakty přebijí.

## Akce pro CI v Dockeru

Pro projekty, které v CI pouští `docker compose` a stojí na společných obrazech
z [`typingo-com/docker`](https://github.com/typingo-com/docker).

| akce | vstupy | co dělá |
|---|---|---|
| `registry-login` | `token` (povinný) | přihlásí Docker do DO registry jen pro čtení, na hodinu |
| `compose-up` | `files` (výchozí `docker-compose.yml docker-compose.ci.yml`), `service` (výchozí `app`), `composer-token` (nepovinný) | `.env` z `.env.example`, start kontejnerů, `composer install` ve službě |

```yaml
- uses: actions/checkout@v4

- uses: typingo-com/workflows/.github/actions/registry-login@v4
  with:
    token: ${{ secrets.DIGITAL_OCEAN_TOKEN }}

- uses: typingo-com/workflows/.github/actions/compose-up@v4
  with:
    composer-token: ${{ secrets.COMPOSER_TOKEN }} # jen s privátními balíčky

- run: docker compose exec -T app composer run test
```

- Po `compose-up` stačí v dalších krocích `docker compose …` bez `-f`, soubory drží `COMPOSE_FILE`.
- Na databázi se zvlášť nečeká. Služba aplikace proto musí mít u databáze `depends_on` s `condition: service_healthy`.
- `docker compose down` na konci není potřeba, runner po jobu zaniká.
- Hlavní DO token umí z registry i mazat, na disk runneru se proto nezapisuje. Nepřihlašuj se v CI přes `doctl`.

## `staging.yml` — staging z `main`

Postaví obrazy z commitu, kterému prošlo CI, označí je jeho SHA, jedním commitem
přepíše staging manifesty (`…-staging/…`) a uklidí staré SHA tagy. Na produkční
manifesty a verzované tagy nesahá.

```yaml
name: Staging

on:
  workflow_run:
    workflows: ["CI"]        # přesné jméno CI workflow aplikace
    types: [completed]
    branches: [main]
  workflow_dispatch:

concurrency:
  group: staging-deploy
  cancel-in-progress: false

jobs:
  deploy:
    uses: typingo-com/workflows/.github/workflows/staging.yml@v3
    with:
      images: |
        [
          {"name": "linka"},
          {"name": "linka-gateway", "dockerfile": ".infrastructure/gateway.Dockerfile"}
        ]
    secrets:
      DIGITAL_OCEAN_TOKEN: ${{ secrets.DIGITAL_OCEAN_TOKEN }}
      INFRASTRUCTURE_REPO_PAT: ${{ secrets.INFRASTRUCTURE_REPO_PAT }}
```

Secrets jsou stejné jako u produkce, i nepovinné `COMPOSER_TOKEN` a `PENTEST_TOKEN`.

| vstup | povinný | default | k čemu |
|---|---|---|---|
| `images` | ano | — | JSON pole obrazů; `dockerfile` je nepovinný (`.infrastructure/Dockerfile`) |
| `include_paths` | ne | `-staging/` | regex na cestu manifestu, který se smí přepsat |
| `keep_tags` | ne | `5` | kolik SHA tagů nechat na obraz |
| `registry`, `infra_repo`, `infra_ref`, `build_target`, `pentest_app` | ne | jako u produkce | |

- Každý obraz musí mít v infra repu staging manifest, jinak deploy selže.
- Podmínku na zelené CI a na vlastní repo má sdílené workflow v sobě. Pull
  request z cizího forku se nenasadí, ani když jeho větev jmenuje `main`.
- Další build argumenty a secrets pro build (Sentry apod.) zatím neumí.

## `pentest-report` — verze do Pentestu

Přečte verzi PHP/Pythonu a nainstalované balíčky a pošle je do Pentestu. Nikdy
neshodí nasazení, nejvýš vypíše varování.

**Aplikace s naším workflow.** Obě workflow hlášení spustí po deployi samy, když
dostanou `pentest_app` a `PENTEST_TOKEN`. Obrazy jedné aplikace mají stejný slug:

```yaml
    with:
      image_name: stopky
      pentest_app: stopky
    secrets:
      PENTEST_TOKEN: ${{ secrets.PENTEST_TOKEN }}
```

**Aplikace s vlastním workflow** přidá jeden krok. Patří za nasazení a před
mazání starých tagů, na stroj přihlášený do registry:

```yaml
      - uses: typingo-com/workflows/pentest-report@v3
        timeout-minutes: 5
        continue-on-error: true
        with:
          token: ${{ secrets.PENTEST_TOKEN }}
          app: moje-aplikace
          environment: production      # nebo staging
          version: ${{ github.ref_name }}
          image: registry.example.com/moje-aplikace:${{ github.ref_name }}
```

Čte se z obrazu, ne ze zámku: zámek nezná setinkovou verzi PHP a některé obrazy
ho nemají.

**Composerový balíček** nemá obraz ani prostředí. Místo nich dostane `package`,
složku s `composer.json`. Krok patří do workflow, které balíček vydává, za
`composer install`. Celé workflow s akcí `php-composer`:

```yaml
name: Release

on:
  release:
    types: [published]

jobs:
  pentest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: shivammathur/setup-php@v2
        with:
          php-version: '8.4'
      - uses: typingo-com/workflows/.github/actions/php-composer@v3
        with:
          composer-token: ${{ secrets.COMPOSER_TOKEN }} # jen s privátními balíčky
      - uses: typingo-com/workflows/pentest-report@v3
        with:
          token: ${{ secrets.PENTEST_TOKEN }}
          app: muj-balicek
          version: ${{ github.ref_name }}
          package: .
```

Z balíčku se jen čtou soubory, žádný jeho kód se nespustí. PHP se hlásí to, které
je na stroji.

Vyplňuje se buď `package`, nebo `image` a `environment`. Jinak se nic neodešle.

- **Celé hlášení, nebo žádné.** Když se z obrazu něco přečíst nedá, neodešle se nic
  a je tu varování. Co v hlášení chybí, to by Pentest bral jako odebrané, a tedy
  opravené.
- **Návrat ke starší verzi** se musí ohlásit taky, Pentest zná jen poslední hlášení.
  Vracej se proto přes produkční workflow (spusť znovu to ke staršímu vydání). Po
  ručním návratu v manifestech pošli hlášení za běžící verzi sám, na stroji
  s Dockerem přihlášeném do registry. `PENTEST_TOKEN` měj v proměnné, ne v příkazu:

```sh
PENTEST_APP=<slug> PENTEST_VERSION=<běžící verze> \
  PENTEST_ENVIRONMENT=production PENTEST_IMAGE=<její obraz> pentest-report/report.sh
```

- **Kde se knihovny hledají.** PHP obraz musí mít `vendor/composer/installed.json`
  v pracovní složce (`WORKDIR`). U Pythonu musí být prostředí aplikace první na
  `PATH`: spustí se `python`, a když není, `python3`. Najde-li se u PHP nebo
  Pythonu jen prázdno (u Pythonu i samotné `pip`, `setuptools` a `wheel`), nejspíš
  se četlo jinde a neodešle se nic. Aplikace, která opravdu žádné knihovny nemá,
  se proto hlásit nedá.
- **Python ze systému** (třeba `python3` z Debianu) se nesleduje: distribuce
  opravuje chyby pod starými čísly verzí a porovnání by hlásilo plané poplachy.
  Log to řekne a PHP se nahlásí jako jindy.
- **Soukromé balíčky.** Co není z Packagistu nebo PyPI, označí se jako soukromé
  a Pentest se na to nikde venku neptá. Tahle akce názvy balíčků do logu nepíše,
  `composer install` ano: ve veřejném repu dej místo `php-composer` vlastní krok
  s `composer install --quiet`.
  Pythoní balíček ze soukromého indexu se ale od veřejného poznat nedá, takový
  zatím nehlaste.
- **Zkouška u sebe, bez odeslání.** Vypíše celou zprávu i s názvy balíčků, proto
  ne na GitHubu:

```sh
PENTEST_DRY_RUN=1 PENTEST_APP=x PENTEST_VERSION=v0 \
  PENTEST_ENVIRONMENT=staging PENTEST_IMAGE=<obraz> pentest-report/report.sh
PENTEST_DRY_RUN=1 PENTEST_APP=x PENTEST_VERSION=v0 \
  PENTEST_PACKAGE=<složka> pentest-report/report.sh
```

## Verzování

Volej na tag, ne na branch:

```yaml
uses: typingo-com/workflows/.github/workflows/production.yml@v3   # ✅
uses: typingo-com/workflows/.github/workflows/production.yml@main # ❌
```

Chyba ve sdíleném workflow by položila všechny aplikace naráz. Každá změna proto
dostane nový tag a aplikace na něj přecházejí jedna po druhé. Vydané tagy se
nikdy neposouvají, ani `v1` a `v2`.

- `v2`: `production.yml` má nepovinný secret `COMPOSER_TOKEN`, jinak je shodné
  s `v1`; kdo privátní balíčky nemá, přecházet nemusí. Nové akce
  `php-composer` a `upload-artifacts`.
- `v3`: `production.yml` má nepovinný vstup `pentest_app` a secret
  `PENTEST_TOKEN`, jinak je shodné s `v2`; kdo verze nehlásí, přecházet nemusí.
  Nové sdílené `staging.yml` a akce `pentest-report`. Starší tag nový vstup ani
  secret nezná a workflow by se vůbec nespustilo, proto na `@v3` přejdi ve stejné
  změně, ve které je přidáš.

- `v4`: nové akce `registry-login` a `compose-up`. `production.yml`, `staging.yml` i `pentest-report` jsou shodné
  s `v3`.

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
