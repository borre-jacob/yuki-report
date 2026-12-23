// Cloudflare Worker "yuki-puderlarm": e-mails members who have turned it on when powder is expected at one of their
// favourite resorts, in the areas (Japan, Scandinavia, the Alps, North America) they have chosen. Only favourites:
// a chosen area never adds resorts the member has not saved. Set-up in tools/alerts/README.md; the database part is supabase/alerts.sql.
//
// It runs every 15 minutes. A member is mailed at most once a day, from seven in the morning where they are, and the
// same resort and powder day is never mailed twice. The powder days come from data/powder.json on the site
// (tools/build_powder.py), so the mail says the same as the app.
//
// Settings in Cloudflare (Settings -> Variables and Secrets):
//   SUPABASE_SECRET_KEY  secret, the Supabase secret key (full access to the database: keep it only there)
//   RESEND_API_KEY       secret, a Resend key that may only send
//   WORKER_URL           text, this worker's own address (for the link that turns the alert off)
//   TEST_EMAIL           text, optional: only this address is mailed, at any hour. Remove it to start for real.
//   REMINDER_TO          text, optional: the owner's address, mailed once on REMIND_ON about the timer's GitHub token

// Keep this file ASCII-only: Swedish letters are written as \u escapes (a-ring = \u00e5, a-uml = \u00e4, o-uml = \u00f6), because the
// code is pasted by hand into Cloudflare and some clipboard routes turn UTF-8 text into garbage ("p\u221a\u2022" instead of the Swedish word).
const SITE = "https://yukireport.com";
const SUPABASE = "https://whdxwcmwslqhuzvjxbth.supabase.co";
const FROM = "Yuki Report <noreply@yukireport.com>";
const HOURS = [7, 8];        // the member's local hours in which the mail may go
const MAX_PER_RUN = 80;      // Resend's free plan: 100 mails a day, shared with the login mails
const MAX_AGE_H = 30;        // a powder list older than this is not sent
const REMIND_ON = "2027-12-09";   // a week before the GitHub token of tools/timer/ (made 2026-12-16 for a year) goes out
const AREAS = ["japan", "scandinavia", "alps", "namerica"];

async function db(env, path, options = {}){
  const key = env.SUPABASE_SECRET_KEY;
  const headers = {apikey: key, "Content-Type": "application/json", ...options.headers};
  if (key.startsWith("eyJ")) headers.Authorization = `Bearer ${key}`;   // (the older kind of key is also a token)
  const res = await fetch(`${SUPABASE}/rest/v1/${path}`, {...options, headers});
  if (!res.ok) throw new Error(`Supabase ${res.status}: ${(await res.text()).slice(0, 200)}`);
  const text = await res.text();
  return text ? JSON.parse(text) : null;
}

// The link that turns the alert off carries a signature, so nobody can turn off someone else's
async function sign(env, user){
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(env.SUPABASE_SECRET_KEY), {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
  const mac = await crypto.subtle.sign("HMAC", key, enc.encode("unsubscribe:" + user));
  return [...new Uint8Array(mac)].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

// The date and hour right now in the member's time zone (Stockholm if the stored zone is unknown)
function localNow(tz, now = new Date()){
  let zone = tz;
  try { new Intl.DateTimeFormat("en", {timeZone: zone}); } catch { zone = "Europe/Stockholm"; }
  return {date: new Intl.DateTimeFormat("en-CA", {timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit"}).format(now),
    hour: +new Intl.DateTimeFormat("en-GB", {timeZone: zone, hour: "2-digit", hourCycle: "h23"}).format(now)};
}

// The powder days with at least the snow the member asked for, that they have not been told about yet, at their
// favourite resorts. Only favourites, and only those in the areas the member chose (none chosen: every area, which is
// how the members from before the choice were covered).
export function news(member, powder, now = new Date()){
  const sent = new Set(member.sent || []);
  const chosen = (member.areas || []).filter(a => AREAS.includes(a));
  const fresh = id => {
    // Favourite ids come from the members: an id such as "constructor" must not find what every object inherits
    if (!Object.hasOwn(powder.resorts, id)) return null;
    const r = powder.resorts[id];
    if (chosen.length && !chosen.includes(r.area)) return null;
    const today = new Date(now.getTime() + (r.utc_offset_seconds || 0) * 1000).toISOString().slice(0, 10);
    // "powder" is every coming powder day that reaches the limit; "days" those not mailed before
    const powderDays = r.days.filter(d => d.d >= today && d.cm >= (member.min_cm || 10));
    const days = powderDays.filter(d => !sent.has(`${id}|${d.d}`));
    if (!days.length) return null;
    // All new snow day by day from today on, powder or not, rounded so the total is the sum of what is shown
    const coming = Object.entries(r.fall || {}).filter(([d]) => d >= today).sort().map(([d, cm]) => ({d, cm: Math.round(cm)}));
    return {id, name: r.name, days, powder: powderDays, coming, total: coming.reduce((sum, d) => sum + d.cm, 0)};
  };
  const most = r => Math.max(...r.days.map(d => d.cm)), byMost = (a, b) => most(b) - most(a);
  const favourites = [...new Set(member.resorts || [])].map(fresh).filter(Boolean).sort(byMost);
  return {favourites, all: favourites};
}

export function mail(member, found, offLink, test = false){
  const en = member.lang === "en", T = (sv, e) => en ? e : sv, locale = en ? "en-GB" : "sv-SE";
  const day = d => new Intl.DateTimeFormat(locale, {weekday: "long", day: "numeric", month: "numeric", timeZone: "UTC"}).format(new Date(d + "T12:00:00Z"));
  const weekday = d => new Intl.DateTimeFormat(locale, {weekday: "long", timeZone: "UTC"}).format(new Date(d + "T12:00:00Z"));
  const kind = d => (d.kind === "dry" ? T("torrt puder", "dry powder") : d.kind === "powder" ? T("puder", "powder") : T("nysn\u00f6", "new snow")) + (d.windy ? T(" i h\u00e5rd vind", " in strong wind") : "");
  const url = id => `${SITE}/${en ? "en" : "sv"}/${id}/`;
  // "i dag" and "i morgon" are the member's own (run() sets member.today); other days by name
  const after = n => member.today && new Date(Date.parse(member.today) + n * 86400e3).toISOString().slice(0, 10);
  const near = d => d === member.today ? T("i dag", "today") : d === after(1) ? T("i morgon", "tomorrow") : "";
  const cap = s => s[0].toUpperCase() + s.slice(1);
  const join = list => list.length < 2 ? list.join("") : list.slice(0, -1).join(", ") + T(" och ", " and ") + list[list.length - 1];
  const when = r => T("Puder kommer ", "Powder ") + join(r.powder.map((d, i) => near(d.d) || (!i || near(r.powder[i - 1].d) ? T("p\u00e5 ", "on ") : "") + weekday(d.d)));
  // For each resort: every coming day, the powder days marked, then the total
  const rows = r => {
    const powder = new Map(r.powder.map(d => [d.d, d]));
    return (r.coming.length ? r.coming : r.powder).map(d => ({label: cap(near(d.d) || day(d.d)), cm: powder.get(d.d)?.cm ?? d.cm, powder: powder.get(d.d)}));
  };
  const textBlock = r => [r.name, `  ${when(r)}`, ...rows(r).map(x => `  ${x.powder ? "*" : " "} ${x.label}: ${x.cm} cm${x.powder ? " " + kind(x.powder) : ""}`),
    ...(r.coming.length ? [`    ${T("Totalt", "Total")}: ${r.total} cm`] : []), `  ${url(r.id)}`];
  const td = "padding:5px 8px;border-bottom:1px solid #e6ebf3;vertical-align:middle;";
  const htmlBlock = r => {
    const head = `<a href="${url(r.id)}" style="color:#2f6fd6;font-weight:700;font-size:16px;text-decoration:none">${esc(r.name)}</a><br>`;
    return `<div style="margin:0 0 20px">${head}<b>${esc(when(r))}</b>
<table role="presentation" style="border-collapse:collapse;width:100%;margin-top:6px;font-size:14px">
${rows(r).map(x => `<tr style="${x.powder ? "background:#e8f1fd;font-weight:700" : "color:#5b6880"}">
<td style="${td}white-space:nowrap">${esc(x.label)}</td>
<td style="${td}white-space:nowrap;text-align:right">${x.cm} cm</td>
<td style="${td}width:100%">${x.cm > 0 ? `<div style="height:9px;border-radius:5px;background:${x.powder ? "#2f6fd6" : "#b9c5da"};width:${Math.max(4, Math.min(100, x.cm * 2.5))}%"></div>` : ""}${x.powder ? `<div style="font-size:12px;font-weight:400">${esc(kind(x.powder))}</div>` : ""}</td></tr>`).join("")}
${r.coming.length ? `<tr><td style="padding:5px 8px">${T("Totalt", "Total")}</td><td style="padding:5px 8px;text-align:right;white-space:nowrap"><b>${r.total} cm</b></td><td></td></tr>` : ""}</table></div>`;
  };
  const first = found.favourites[0], title = T("Dina favoriter", "Your favourites");
  const best = first?.days.reduce((a, d) => d.cm > a.cm ? d : a);
  // One resort: how much, where and when. Several: how many, and from when.
  const from = found.all.flatMap(r => r.powder.map(d => d.d)).sort()[0];
  const subject = !first ? T("Testmejl fr\u00e5n puderlarmet", "Test mail from the powder alert")
    : T("Puder p\u00e5 v\u00e4g: ", "Powder coming: ") + (found.all.length > 1
      ? T(`${found.all.length} orter fr\u00e5n ${near(from) || weekday(from)}`, `${found.all.length} resorts from ${near(from) || weekday(from)}`)
      : `${best.cm} cm ${T("i", "in")} ${first.name} ${near(best.d) || T("p\u00e5 ", "on ") + weekday(best.d)}`);
  const intro = !first ? T("Puderlarmet fungerar. Just nu v\u00e4ntas inget puder som n\u00e5r din gr\u00e4ns.", "The powder alert works. No powder that reaches your limit is expected right now.")
    : T("Packa v\u00e4skan, nu \u00e4r det puder p\u00e5 v\u00e4g!", "Pack your bag, powder is on the way!");
  const caution = T("Nysn\u00f6 och vind kan h\u00f6ja lavinfaran. Kolla lavinl\u00e4get innan du \u00e5ker utanf\u00f6r pisten.",
    "New snow and wind can raise the avalanche danger. Check the avalanche bulletin before you ski off-piste.");
  const min = member.min_cm || 10;
  const why = T(`Du f\u00e5r mejlet f\u00f6r att du har slagit p\u00e5 puderlarmet p\u00e5 Yuki Report f\u00f6r dina favoritorter, med gr\u00e4nsen minst ${min} cm p\u00e5 en dag. Siffrorna \u00e4r prognoser f\u00f6r toppen och kan \u00e4ndras, s\u00e4rskilt f\u00f6r dagar l\u00e4ngre fram.`,
    `You get this because you turned on the powder alert on Yuki Report for your favourite resorts, set to at least ${min} cm in a day. The figures are forecasts for the top and can change, especially for days further ahead.`);
  const off = T("St\u00e4ng av puderlarmet", "Turn off the powder alert");
  const text = [intro, "", ...(first ? [title.toUpperCase(), ...found.favourites.flatMap(r => [...textBlock(r), ""]), caution, ""] : []), why, `${off}: ${offLink}`].join("\n");
  const html = `<div style="font-family:system-ui,sans-serif;color:#14213a;max-width:520px"><h2 style="font-size:19px">${esc(intro)}</h2>
${first ? `<h3 style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#5b6880;margin:20px 0 8px">${esc(title)}</h3>
${found.favourites.map(htmlBlock).join("")}` : ""}
${first ? `<p style="background:#fff4e5;padding:10px 12px;border-radius:8px">${esc(caution)}</p>` : ""}
<p style="font-size:12px;color:#5b6880">${esc(why)}<br><a href="${esc(offLink)}" style="color:#5b6880">${esc(off)}</a></p></div>`;
  return {from: FROM, to: [member.email], subject, text, html,
    headers: {"List-Unsubscribe": `<${offLink}>`, "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}};
}

// The one mail to the owner about renewing the timer's GitHub token, or null on every other day and hour
export function reminder(env, now = new Date()){
  const to = (env.REMINDER_TO || "").trim(), {date, hour} = localNow("Europe/Stockholm", now);
  if (!to || date !== REMIND_ON || !HOURS.includes(hour)) return null;
  const text = ["Hej!", "",
    "GitHub-nyckeln som timern yuki-timer anv\u00e4nder g\u00e5r ut om ungef\u00e4r en vecka. F\u00f6rnya den innan dess, annars uppdateras sn\u00f6- och lavindatan mer s\u00e4llan.", "",
    "1. \u00d6ppna https://github.com/settings/personal-access-tokens, v\u00e4lj yuki-timer och skapa en ny nyckel (Regenerate token), ett \u00e5r fram\u00e5t. Kopiera den.",
    "2. \u00d6ppna https://dash.cloudflare.com, v\u00e4lj Workers & Pages, yuki-timer, Settings, Variables and Secrets. Byt v\u00e4rdet p\u00e5 GITHUB_TOKEN mot den nya nyckeln och tryck Deploy.", "",
    "Mejlet skickas bara den h\u00e4r g\u00e5ngen. Vill du bli p\u00e5mind n\u00e4sta \u00e5r ocks\u00e5, \u00e4ndra datumet REMIND_ON i tools/alerts/worker.js."].join("\n");
  return {from: FROM, to: [to], subject: "F\u00f6rnya GitHub-nyckeln f\u00f6r Yuki Reports timer", text};
}

async function remind(env){
  const msg = reminder(env);
  if (!msg) return;
  // Asked every quarter of an hour of those two hours: Resend sends one mail per idempotency key and day
  const res = await fetch("https://api.resend.com/emails", {method: "POST",
    headers: {Authorization: `Bearer ${env.RESEND_API_KEY}`, "Content-Type": "application/json", "Idempotency-Key": `timer-token-${REMIND_ON}`},
    body: JSON.stringify(msg)});
  if (!res.ok) throw new Error(`Resend ${res.status}: ${(await res.text()).slice(0, 300)}`);
  console.log("token reminder sent");
}

async function run(env){
  const res = await fetch(`${SITE}/data/powder.json`, {headers: {"Cache-Control": "no-cache"}});
  if (!res.ok) throw new Error(`powder.json ${res.status}`);
  const powder = await res.json();
  if (Date.now() - Date.parse(powder.at) > MAX_AGE_H * 3600e3) throw new Error(`powder.json is from ${powder.at}, too old`);
  const members = await db(env, "rpc/powder_recipients", {method: "POST", body: "{}"});
  const test = (env.TEST_EMAIL || "").trim().toLowerCase();
  const mails = [], rows = [], mailed = [];
  let failed = 0;
  for (const m of members){
    // One member's mail that cannot be made must not stop everyone else's
    try {
      if (test && m.email.toLowerCase() !== test) continue;
      const {date, hour} = localNow(m.tz);
      if (m.last_sent === date || (!test && !HOURS.includes(hour))) continue;
      const found = news(m, powder);
      if (!found.all.length && !test) continue;
      const msg = mail({...m, today: date}, found, `${env.WORKER_URL.replace(/\/$/, "")}/av?u=${m.user_id}&s=${await sign(env, m.user_id)}`, !!test);
      const events = found.all.flatMap(r => r.days.map(d => ({resort: r.id, day: d.d})));
      // Added only once the mail is made, so a member who fails leaves nothing behind
      mails.push(msg);
      mailed.push(`and(user_id.eq.${m.user_id},sent_on.eq.${date})`);
      for (const e of events.length ? events : [{resort: "test", day: date}]) rows.push({user_id: m.user_id, sent_on: date, ...e});
    } catch (e) {
      failed++;
      console.log(`a member was skipped: ${e.message}`);
    }
    if (mails.length >= MAX_PER_RUN) break;
  }
  console.log(`${members.length} members, ${mails.length} mails${failed ? `, ${failed} skipped` : ""}`);
  if (!mails.length) return;
  // Written down before sending, so a failure in between can never lead to the same mail every quarter of an hour
  await db(env, "powder_sent?on_conflict=user_id,resort,day", {method: "POST", headers: {Prefer: "resolution=ignore-duplicates"}, body: JSON.stringify(rows)});
  const sent = await fetch("https://api.resend.com/emails/batch", {method: "POST",
    headers: {Authorization: `Bearer ${env.RESEND_API_KEY}`, "Content-Type": "application/json"}, body: JSON.stringify(mails)});
  if (!sent.ok){
    const why = (await sent.text()).slice(0, 300);
    // (a member gets one mail a day, so these are exactly the rows just written; one request however many there are)
    await db(env, `powder_sent?or=(${mailed.join(",")})`, {method: "DELETE"});
    throw new Error(`Resend ${sent.status}: ${why}`);
  }
  // Old rows are of no use: the days they are about have passed
  await db(env, `powder_sent?day=lt.${new Date(Date.now() - 30 * 86400e3).toISOString().slice(0, 10)}`, {method: "DELETE"});
}

const page = (title, body, status = 200) => new Response(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title>
<body style="font-family:system-ui,sans-serif;color:#14213a;max-width:420px;margin:48px auto;padding:0 20px"><h1 style="font-size:21px">${title}</h1>${body}`,
  {status, headers: {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}});

export default {
  async scheduled(event, env){
    // Neither job may stop the other
    await remind(env).catch(e => console.log(`token reminder failed: ${e.message}`));
    await run(env);
  },
  // The unsubscribe link: a page with a button (mail scanners open links, so opening it changes nothing), and the
  // button, or a mail program's own "unsubscribe", posts to the same address
  async fetch(req, env){
    const url = new URL(req.url), user = url.searchParams.get("u") || "", sig = url.searchParams.get("s") || "";
    if (url.pathname !== "/av") return new Response("Yuki Report", {status: 404});
    if (!/^[0-9a-f-]{36}$/.test(user) || sig !== await sign(env, user)) return page("L\u00e4nken g\u00e4ller inte", "<p>St\u00e4ng av puderlarmet i menyn p\u00e5 yukireport.com.</p><p>This link is not valid. Turn the alert off in the menu on yukireport.com.</p>", 403);
    if (req.method !== "POST") return page("St\u00e4ng av puderlarmet?", `<form method="post"><button style="font:600 15px system-ui;background:#2f6fd6;color:#fff;border:0;border-radius:999px;padding:11px 22px">St\u00e4ng av / Turn off</button></form>`);
    await db(env, `powder_alerts?user_id=eq.${user}`, {method: "DELETE"});
    return page("Puderlarmet \u00e4r avst\u00e4ngt", `<p>Du kan sl\u00e5 p\u00e5 det igen i menyn p\u00e5 <a href="${SITE}">yukireport.com</a>.</p><p>The powder alert is off.</p>`);
  },
};
