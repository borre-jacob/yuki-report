// Cloudflare Worker "yuki-puderlarm": e-mails members who have turned it on when powder is expected at one of their
// favourite resorts or in the areas they have chosen. Set-up in tools/alerts/README.md; the database part is supabase/alerts.sql.
//
// It runs every 15 minutes. A member is mailed at most once a day, from seven in the morning where they are, and the
// same resort and powder day is never mailed twice. The powder days come from data/powder.json on the site
// (tools/build_powder.py), so the mail says the same as the app.
//
// Settings in Cloudflare (Settings → Variables and Secrets):
//   SUPABASE_SECRET_KEY  secret, the Supabase secret key (full access to the database: keep it only there)
//   RESEND_API_KEY       secret, a Resend key that may only send
//   WORKER_URL           text, this worker's own address (for the link that turns the alert off)
//   TEST_EMAIL           text, optional: only this address is mailed, at any hour. Remove it to start for real.

const SITE = "https://yukireport.com";
const SUPABASE = "https://whdxwcmwslqhuzvjxbth.supabase.co";
const FROM = "Yuki Report <noreply@yukireport.com>";
const HOURS = [7, 8];        // the member's local hours in which the mail may go
const MAX_PER_RUN = 80;      // Resend's free plan: 100 mails a day, shared with the login mails
const MAX_AGE_H = 30;        // a powder list older than this is not sent
const PER_AREA = 5;          // resorts listed for each chosen area
const AREAS = {japan: ["Japan", "Japan"], scandinavia: ["Skandinavien", "Scandinavia"], alps: ["Alperna", "The Alps"], namerica: ["Nordamerika", "North America"]};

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

// The powder days with at least the snow the member asked for, that they have not been told about yet: at the
// favourites (all of them), and in the chosen areas (the resorts with most snow; the rest are only counted). "all"
// is everything this mail covers, so the resorts that were only counted do not come back one by one the next day.
export function news(member, powder, now = new Date()){
  const sent = new Set(member.sent || []);
  const fresh = id => {
    const r = powder.resorts[id];
    if (!r) return null;
    const today = new Date(now.getTime() + (r.utc_offset_seconds || 0) * 1000).toISOString().slice(0, 10);
    const days = r.days.filter(d => d.d >= today && d.cm >= (member.min_cm || 10) && !sent.has(`${id}|${d.d}`));
    if (!days.length) return null;
    // All new snow from today on, powder or not, and the last day it covers
    const coming = Object.entries(r.fall || {}).filter(([d]) => d >= today);
    return {id, name: r.name, days, total: Math.round(coming.reduce((sum, [, cm]) => sum + cm, 0)), until: coming.map(([d]) => d).sort().pop()};
  };
  const most = r => Math.max(...r.days.map(d => d.cm)), byMost = (a, b) => most(b) - most(a);
  const favourites = (member.resorts || []).map(fresh).filter(Boolean).sort(byMost);
  const taken = new Set(favourites.map(r => r.id)), all = [...favourites], areas = [];
  for (const area of Object.keys(AREAS).filter(a => (member.areas || []).includes(a))){
    const list = Object.keys(powder.resorts).filter(id => powder.resorts[id].area === area && !taken.has(id)).map(fresh).filter(Boolean).sort(byMost);
    if (list.length){ areas.push({area, list: list.slice(0, PER_AREA), more: Math.max(0, list.length - PER_AREA)}); all.push(...list); }
  }
  return {favourites, areas, all};
}

export function mail(member, found, offLink, test = false){
  const en = member.lang === "en", T = (sv, e) => en ? e : sv, locale = en ? "en-GB" : "sv-SE";
  const day = d => new Intl.DateTimeFormat(locale, {weekday: "long", day: "numeric", month: "numeric", timeZone: "UTC"}).format(new Date(d + "T12:00:00Z"));
  const weekday = d => new Intl.DateTimeFormat(locale, {weekday: "long", timeZone: "UTC"}).format(new Date(d + "T12:00:00Z"));
  const kind = d => (d.kind === "dry" ? T("torrt puder", "dry powder") : d.kind === "powder" ? T("puder", "powder") : T("nysnö", "new snow")) + (d.windy ? T(" i hård vind", " in strong wind") : "");
  const url = id => `${SITE}/${en ? "en" : "sv"}/${id}/`;
  const until = r => T(`Totalt till och med ${day(r.until)}`, `Total through ${day(r.until)}`);
  // Favourites first, then one part for each chosen area
  const parts = [...(found.favourites.length ? [{title: T("Dina favoriter", "Your favourites"), list: found.favourites, more: 0}] : []),
    ...found.areas.map(a => ({title: T(...AREAS[a.area]), list: a.list, more: a.more}))];
  const listed = parts.flatMap(p => p.list), first = listed[0];
  const best = first?.days.reduce((a, d) => d.cm > a.cm ? d : a), others = found.all.length - 1;
  const subject = !first ? T("Testmejl från puderlarmet", "Test mail from the powder alert")
    : T("Puder på väg: ", "Powder coming: ") + `${first.name} ${weekday(best.d)} ${best.cm} cm` + (others > 0 ? T(` och ${others} till`, ` and ${others} more`) : "");
  const intro = !first ? T("Puderlarmet fungerar. Just nu väntas inget puder som når din gräns.", "The powder alert works. No powder that reaches your limit is expected right now.")
    : found.areas.length ? T("Snart puder på väg.", "Powder is on the way.") : T("Snart puder vid dina favoriter.", "Powder is on the way at your favourites.");
  const caution = T("Nysnö och vind kan höja lavinfaran. Kolla lavinläget innan du åker utanför pisten.",
    "New snow and wind can raise the avalanche danger. Check the avalanche bulletin before you ski off-piste.");
  const min = member.min_cm || 10;
  const why = T(`Du får mejlet för att du har slagit på puderlarmet på Yuki Report, med gränsen minst ${min} cm på en dag. Siffrorna är prognoser för toppen och kan ändras, särskilt för dagar längre fram.`,
    `You get this because you turned on the powder alert on Yuki Report, set to at least ${min} cm in a day. The figures are forecasts for the top and can change, especially for days further ahead.`);
  const off = T("Stäng av puderlarmet", "Turn off the powder alert");
  const moreText = n => T(`och ${n} orter till med puder`, `and ${n} more resorts with powder`);
  const text = [intro, "", ...parts.flatMap(p => [p.title.toUpperCase(), ...p.list.flatMap(r => [r.name, ...(r.until ? [`  ${until(r)}: ${r.total} cm`] : []), ...r.days.map(d => `  ${day(d.d)}: ${d.cm} cm ${kind(d)}`), `  ${url(r.id)}`]),
    ...(p.more ? [moreText(p.more) + `: ${SITE}`] : []), ""]), ...(first ? [caution, ""] : []), why, `${off}: ${offLink}`].join("\n");
  const html = `<div style="font-family:system-ui,sans-serif;color:#14213a;max-width:520px"><h2 style="font-size:19px">${esc(intro)}</h2>
${parts.map(p => `<h3 style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#5b6880;margin:20px 0 8px">${esc(p.title)}</h3>
${p.list.map(r => `<p style="margin:0 0 14px"><a href="${url(r.id)}" style="color:#2f6fd6;font-weight:700;text-decoration:none">${esc(r.name)}</a><br>
${r.until ? `${esc(until(r))}: <b style="font-size:17px">${r.total} cm</b><br>` : ""}${r.days.map(d => `${esc(day(d.d))}: <b>${d.cm} cm</b> ${esc(kind(d))}`).join("<br>")}</p>`).join("")}
${p.more ? `<p style="margin:0 0 14px"><a href="${SITE}" style="color:#2f6fd6">${esc(moreText(p.more))}</a></p>` : ""}`).join("")}
${first ? `<p style="background:#fff4e5;padding:10px 12px;border-radius:8px">${esc(caution)}</p>` : ""}
<p style="font-size:12px;color:#5b6880">${esc(why)}<br><a href="${esc(offLink)}" style="color:#5b6880">${esc(off)}</a></p></div>`;
  return {from: FROM, to: [member.email], subject, text, html,
    headers: {"List-Unsubscribe": `<${offLink}>`, "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}};
}

async function run(env){
  const res = await fetch(`${SITE}/data/powder.json`, {headers: {"Cache-Control": "no-cache"}});
  if (!res.ok) throw new Error(`powder.json ${res.status}`);
  const powder = await res.json();
  if (Date.now() - Date.parse(powder.at) > MAX_AGE_H * 3600e3) throw new Error(`powder.json is from ${powder.at}, too old`);
  const members = await db(env, "rpc/powder_recipients", {method: "POST", body: "{}"});
  const test = (env.TEST_EMAIL || "").trim().toLowerCase();
  const mails = [], rows = [], mailed = [];
  for (const m of members){
    if (test && m.email.toLowerCase() !== test) continue;
    const {date, hour} = localNow(m.tz);
    if (m.last_sent === date || (!test && !HOURS.includes(hour))) continue;
    const found = news(m, powder);
    if (!found.all.length && !test) continue;
    mails.push(mail(m, found, `${env.WORKER_URL.replace(/\/$/, "")}/av?u=${m.user_id}&s=${await sign(env, m.user_id)}`, !!test));
    mailed.push(`and(user_id.eq.${m.user_id},sent_on.eq.${date})`);
    const events = found.all.flatMap(r => r.days.map(d => ({resort: r.id, day: d.d})));
    for (const e of events.length ? events : [{resort: "test", day: date}]) rows.push({user_id: m.user_id, sent_on: date, ...e});
    if (mails.length >= MAX_PER_RUN) break;
  }
  console.log(`${members.length} members, ${mails.length} mails`);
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
  async scheduled(event, env){ await run(env); },
  // The unsubscribe link: a page with a button (mail scanners open links, so opening it changes nothing), and the
  // button, or a mail program's own "unsubscribe", posts to the same address
  async fetch(req, env){
    const url = new URL(req.url), user = url.searchParams.get("u") || "", sig = url.searchParams.get("s") || "";
    if (url.pathname !== "/av") return new Response("Yuki Report", {status: 404});
    if (!/^[0-9a-f-]{36}$/.test(user) || sig !== await sign(env, user)) return page("Länken gäller inte", "<p>Stäng av puderlarmet i menyn på yukireport.com.</p><p>This link is not valid. Turn the alert off in the menu on yukireport.com.</p>", 403);
    if (req.method !== "POST") return page("Stäng av puderlarmet?", `<form method="post"><button style="font:600 15px system-ui;background:#2f6fd6;color:#fff;border:0;border-radius:999px;padding:11px 22px">Stäng av / Turn off</button></form>`);
    await db(env, `powder_alerts?user_id=eq.${user}`, {method: "DELETE"});
    return page("Puderlarmet är avstängt", `<p>Du kan slå på det igen i menyn på <a href="${SITE}">yukireport.com</a>.</p><p>The powder alert is off.</p>`);
  },
};
