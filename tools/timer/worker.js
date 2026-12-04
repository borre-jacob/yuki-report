// Cloudflare Worker: starts the workflow "Publicera appen" every third hour (cron trigger, UTC), because GitHub's own
// schedule skips most of its runs. Needs the secret GITHUB_TOKEN: a fine-grained token for this repo only, with
// Actions: read and write. Never put the token in this file. Set-up: README.md beside this file.
const DISPATCH = "https://api.github.com/repos/borre-jacob/yuki-report/actions/workflows/pages.yml/dispatches";
const TRIES = 3, PAUSE = 20000;

async function start(token) {
  if (!token) throw new Error("Hemligheten GITHUB_TOKEN saknas");
  for (let attempt = 1; ; attempt++) {
    let failure, again = true;
    try {
      const res = await fetch(DISPATCH, {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${token.trim()}`,
          "Accept": "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "yuki-report-timer",
        },
        body: JSON.stringify({ ref: "main" }),
      });
      if (res.ok) return console.log("Körningen startad");
      failure = `GitHub svarade ${res.status}: ${(await res.text()).slice(0, 300)}`;
      again = res.status >= 500 || res.status === 429;   // a wrong or expired token does not get better by retrying
    } catch (e) {
      failure = `Nätverksfel: ${e.message}`;
    }
    if (!again || attempt >= TRIES) throw new Error(failure);   // shows as a failed event in Cloudflare
    await new Promise(r => setTimeout(r, PAUSE));
  }
}

export default {
  async scheduled(controller, env) {
    await start(env.GITHUB_TOKEN);
  },
  // Visiting the address does nothing, so nobody else can start runs
  async fetch() {
    return new Response("Yuki Report-timer. Startar bara på schema.\n", { headers: { "content-type": "text/plain; charset=utf-8" } });
  },
};
