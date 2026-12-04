# Timer för datahämtningen

GitHubs eget schema hoppar över de flesta körningarna. En liten Cloudflare Worker (`worker.js`) startar därför arbetsflödet "Publicera appen" var tredje timme. GitHubs schema finns kvar som reserv och hämtar bara när datan är äldre än 3,5 timmar.

Cloudflares gratisplan räcker: en av fem tillåtna schematriggers, ett anrop till GitHub per körning. Namnen på knapparna nedan kan skilja sig lite i Cloudflares och GitHubs gränssnitt.

## 1. Skapa nyckeln på GitHub

1. Profilbilden → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. **Token name:** `yuki-timer`. **Expiration:** välj ett datum ungefär ett år fram och skriv upp det.
3. **Repository access:** **Only select repositories** → `yuki-report`.
4. **Permissions** → repository permissions → **Actions: Read and write**. Lägg inte till något mer (Metadata: Read-only kommer med automatiskt).
5. **Generate token** och kopiera nyckeln. Den visas bara en gång. Lägg den aldrig i en fil i repot eller i en chatt.

## 2. Skapa timern i Cloudflare

1. Logga in på [dash.cloudflare.com](https://dash.cloudflare.com) (samma konto som besöksstatistiken).
2. **Workers & Pages** → **Create application** → mallen **Hello World** → namn `yuki-timer` → **Deploy**.
3. **Edit code**, ersätt allt med innehållet i `worker.js` → **Deploy**.
4. Workern → **Settings** → **Variables and Secrets** → **Add** → typ **Secret**, namn `GITHUB_TOKEN`, värde nyckeln från steg 1 → **Deploy**.
5. **Settings** → **Triggers** (**Trigger Events**) → lägg till en **Cron Trigger** med `*/5 * * * *` (var femte minut, bara för testet).

## 3. Testa och ställ in schemat

1. Vänta. En ny trigger kan ta upp till 15 minuter att börja gälla. Då syns en körning på [Actions-sidan](https://github.com/borre-jacob/yuki-report/actions/workflows/pages.yml), startad manuellt (`workflow_dispatch`).
2. Ändra sedan triggern till `7 */3 * * *` (kl. 00:07, 03:07, 06:07 … UTC, det vill säga 01:07, 04:07, 07:07 … svensk vintertid).

## Om det slutar fungera

Workern → **Settings** → **Trigger Events** → **View events** visar de senaste startarna och fel.

| Fel | Orsak |
|---|---|
| `Hemligheten GITHUB_TOKEN saknas` | Steg 2.4 är inte gjort eller inte publicerat |
| `GitHub svarade 401` | Nyckeln är felkopierad eller har gått ut: skapa en ny (steg 1) och byt värdet |
| `GitHub svarade 403` eller `404` | Nyckeln saknar `yuki-report` eller **Actions: Read and write** |

Tills det är lagat uppdaterar GitHubs eget schema datan, bara mer sällan.
