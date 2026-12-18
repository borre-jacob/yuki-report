# Puderlarmet

Medlemmar som kryssar i *Mejla mig när puder väntas* får högst ett mejl om dagen, på morgonen, upp till tre dagar innan snön väntas. Det gäller bara
deras favoritorter, och de väljer i vilka områden (Japan, Skandinavien, Alperna, Nordamerika) favoriterna ska räknas. Ett valt område lägger aldrig
till orter som de inte har sparat. Inget valt område sparat betyder alla fyra. De väljer själva hur mycket snö som krävs, från 10 cm på en dag.
Puder betyder i övrigt samma sak som i appen. Delarna:

- `tools/build_powder.py` listar orterna med puder på väg i `data/powder.json` (körs av GitHub tillsammans med prognoserna).
- `supabase/alerts.sql` skapar tabellerna i databasen.
- `tools/alerts/worker.js` är utskicket, som körs i Cloudflare.

Nycklarna klistrar du in direkt i Cloudflare. De ska aldrig in i koden, i chatten eller på någon annan plats.

## Sätt upp

### 1. Databasen
Supabase → projektet → **SQL Editor** → **New query**. Klistra in hela [`supabase/alerts.sql`](../../supabase/alerts.sql)
och tryck **Run**. Det ska stå *Success*.

### 2. Nyckeln till Resend
[resend.com](https://resend.com) → **API Keys** → **Create API Key**. Namn: `puderlarm`, behörighet: **Sending access**,
domän: `yukireport.com`. Kopiera nyckeln (den visas en gång).

### 3. Workern i Cloudflare
1. [dash.cloudflare.com](https://dash.cloudflare.com) → **Workers & Pages** → **Create** → **Worker** (börja från "Hello World").
2. Namn: `yuki-puderlarm` → **Deploy**.
3. **Edit code**: ta bort allt, klistra in hela [`worker.js`](worker.js) → **Deploy**.
4. Kopiera workerns adress (slutar på `.workers.dev`).

### 4. Inställningarna
Workern → **Settings** → **Variables and Secrets** → **Add**:

| Namn | Typ | Värde |
|---|---|---|
| `SUPABASE_SECRET_KEY` | Secret | Supabase → **Project Settings** → **API Keys** → *Secret key* |
| `RESEND_API_KEY` | Secret | nyckeln från steg 2 |
| `WORKER_URL` | Text | workerns adress från steg 3 |
| `TEST_EMAIL` | Text | din egen e-postadress (bara under testet) |
| `REMINDER_TO` | Text | din e-postadress, för påminnelsen om timerns GitHub-nyckel |

Supabases hemliga nyckel ger full åtkomst till databasen. Lägg den bara här.

### 5. Schemat
**Settings** → **Triggers** → **Add** → **Cron Triggers** → uttrycket `*/15 * * * *` → spara.

## Testa
1. Slå på puderlarmet i menyn på yukireport.com, med samma e-postadress som i `TEST_EMAIL`, och ha minst en favoritort.
2. Inom ungefär en kvart kommer ett mejl till dig. Väntas inget puder för dina val står det att det är ett testmejl.
   Testmejl skickas högst en gång om dagen.
3. Prova länken **Stäng av puderlarmet** längst ner, och slå på det igen i menyn.

Kommer inget mejl: Cloudflare → workern → **Logs** (slå på loggning) visar antalet medlemmar och eventuella fel.

## Starta på riktigt
Ta bort variabeln `TEST_EMAIL`. Därefter går mejlen till alla som har slagit på larmet, mellan klockan 7 och 9 där de är.

## Bra att veta
- Resends gratisnivå är 100 mejl om dagen och 3 000 i månaden, och inloggningsmejlen räknas in.
- `data/powder.json` finns först efter att GitHub har publicerat sidan med den här ändringen. Håll prognostimern
  igång (`tools/timer/`), annars kan mejlen bygga på gamla prognoser. En lista äldre än 30 timmar skickas inte.
- Samma worker mejlar `REMINDER_TO` en gång, den 9 december 2027, om att förnya timerns GitHub-nyckel. Datumet står som
  `REMIND_ON` i `worker.js`.
- Stänga av allt: ta bort cron-triggern.
