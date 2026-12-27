"use strict";
const $ = (id) => document.getElementById(id);
const node = (tag, text, className) => {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (className) n.className = className;
  return n;
};
const labels = Object.freeze({
  operations: "Operations",
  writing: "Writing",
  openai: "OpenAI",
  microsoft: "Microsoft Learn",
  gemini: "Gemini API",
  cloudflare: "Cloudflare",
});
const label = (id) => Object.hasOwn(labels, id) ? labels[id] : id;
const tag = (item) => node("span", label(item.group), "tag " + item.group);
let data,
  rows,
  mode = "skills";
const panel = $("panel"),
  detail = $("detail");

function copyLine(text) {
  const line = node("div", undefined, "command");
  const button = node("button", "Copy", "copy");
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(line.firstChild);
      const s = getSelection();
      s.removeAllRanges();
      s.addRange(range);
      button.textContent = "Selected";
    }
    setTimeout(() => (button.textContent = "Copy"), 1600);
  };
  line.append(node("code", text), button);
  return line;
}
function present(...elements) {
  detail.replaceChildren(...elements);
  panel.showModal();
  panel.scrollTop = 0;
}
function commandsFor(endpoint) {
  return {
    Codex: "codex mcp add agent-hub --url " + endpoint,
    "Claude Code":
      "claude mcp add --scope user --transport http agent-hub " + endpoint,
    Antigravity: "agy mcp add --type http agent-hub " + endpoint,
    "Gemini CLI":
      "gemini mcp add --scope user --transport http agent-hub " + endpoint,
    Cursor: JSON.stringify(
      { mcpServers: { "agent-hub": { url: endpoint } } },
      null,
      2,
    ),
    "VS Code": JSON.stringify(
      { servers: { "agent-hub": { type: "http", url: endpoint } } },
      null,
      2,
    ),
    OpenCode: JSON.stringify(
      { mcp: { "agent-hub": { type: "remote", url: endpoint } } },
      null,
      2,
    ),
  };
}
function connect() {
  const modes = {
    "Search first · recommended": [
      "/discover/mcp",
      "Search skills and tools together. Open just one result, then call a tool or use Code Mode.",
    ],
    "Standard + Code Mode": [
      "/mcp",
      "Direct tools plus search, get_schema and execute.",
    ],
    "Code Mode · progressive": [
      "/code/mcp",
      "Use just search, get_schema and execute. Pick each binding by name.",
    ],
    "Code Mode · single tool": [
      "/single/mcp",
      "One code tool includes TypeScript definitions for all available bindings.",
    ],
    "Standard MCP": [
      "/direct/mcp",
      "Call individual tools directly, without a code tool.",
    ],
  };
  const style = node("select");
  style.setAttribute("aria-label", "Tool mode");
  for (const name of Object.keys(modes)) style.add(new Option(name, name));
  const address = node("div"),
    example = node("div");
  const choose = node("select");
  choose.setAttribute("aria-label", "Choose your client");
  const commands = commandsFor("");
  Object.keys(commands).forEach((s) => choose.add(new Option(s, s)));
  const cmd = node("div");
  style.onchange = choose.onchange = () => {
    const [path, hint] = modes[style.value];
    const url = location.origin + path;
    address.replaceChildren(node("p", hint), copyLine(url));
    const s = commandsFor(url)[choose.value];
    const code =
      'const p = await codemode.search_skills({query:"release"}); return p.skills.map(s => s.name);';
    const compact = path === "/discover/mcp";
    const isCode = !compact && path !== "/direct/mcp";
    const payload =
      path === "/single/mcp" ? { code } : { code, tools: ["search_skills"] };
    example.replaceChildren(
      node(
        "h3",
        isCode
          ? "Example input for " + (path === "/single/mcp" ? "code" : "execute")
          : compact
            ? "Example input for search"
            : "Try it",
      ),
      copyLine(
        isCode
          ? JSON.stringify(payload, null, 2)
          : compact
            ? JSON.stringify({ query: "release notes", limit: 3 })
            : "Search Agent Hub for release games, then read the controls guide.",
      ),
      node(
        "p",
        isCode
          ? "A run can make 8 tool calls in 25 seconds and return 32 KiB of JSON. The worker has no direct network or file access."
          : compact
            ? "Use open_item on a result id to read a skill or schema. Use call_tool for a single tool, or execute for JavaScript."
            : "Use search_skills and get_skill for detailed instructions.",
      ),
    );

    cmd.replaceChildren(
      copyLine(s),
      node(
        "p",
        s.startsWith("{")
          ? "Merge the entry into your current MCP settings. Preserve your existing servers."
          : "Run once on the agent’s machine, then start a new session.",
      ),
    );
  };
  choose.onchange();
  present(
    node("h2", "Connect an agent"),
    node(
      "p",
      "Use Streamable HTTP on a device that can reach this host. No app token is required.",
    ),
    node("h3", "Tool mode"),
    style,
    address,
    node("h3", "Client"),
    choose,
    cmd,
    example,
    node("h3", "Access"),
    node(
      "p",
      "Everyone who can reach the hub can read the same files. Skill lookup stays here. Documentation calls send the tool arguments to the named provider. Keep private data out of those queries.",
    ),
  );
}
function inspect(item) {
  const heading = node("h2", item.name);
  if (mode === "tools") {
    present(
      tag(item),
      heading,
      node("p", item.description),
      node("h3", "Provider"),
      node("p", item.domain),
      node("h3", "Input schema"),
      node("pre", JSON.stringify(item.parameters, null, 2)),
    );
    return;
  }
  const choose = node("select");
  choose.setAttribute("aria-label", "Skill file");
  item.files.forEach((f) => choose.add(new Option(f, f)));
  choose.value = "SKILL.md";
  const preview = node("div");
  choose.onchange = async () => {
    const key = choose.value;
    const path =
      "/skills/" +
      encodeURIComponent(item.name) +
      "/" +
      key.split("/").map(encodeURIComponent).join("/");
    preview.replaceChildren(node("p", "Opening file…"));
    if (key.endsWith(".png")) {
      const image = node("img");
      image.alt = key;
      image.src = path;
      preview.replaceChildren(image);
    } else {
      try {
        const res = await fetch(path);
        if (!res.ok) throw Error();
        const body = await res.text();
        if (choose.value === key) preview.replaceChildren(node("pre", body));
      } catch {
        if (choose.value === key)
          preview.replaceChildren(
            node("p", "File unavailable. Refresh the catalog and try again."),
          );
      }
    }
    if (choose.value === key) preview.append(copyLine(location.origin + path));
  };
  present(
    tag(item),
    heading,
    node("p", item.description),
    node("h3", "Read with get_skill"),
    copyLine(JSON.stringify({ name: item.name })),
    choose,
    preview,
  );
  choose.onchange();
}
function render() {
  const tidy = (s) =>
    s
      .toLowerCase()
      .normalize("NFKD")
      .replace(/[^\p{Letter}\p{Number}]+/gu, " ")
      .trim()
      .replace(/\b(test flight|open ai|three js|e mail)\b/g, (m) =>
        m.replace(" ", ""),
      );
  const stop = new Set([
    "a",
    "an",
    "and",
    "for",
    "i",
    "need",
    "my",
    "the",
    "how",
    "to",
    "do",
    "can",
    "you",
    "me",
    "help",
    "with",
    "find",
    "please",
    "on",
  ]);
  const q = tidy($("q").value.slice(0, 384))
    .split(" ")
    .filter((w) => w && !stop.has(w))
    .slice(0, 12);
  const group = $("group").value;
  const list = rows
    .filter((r) => !group || r.group === group)
    .map((r) => {
      const title = tidy(r.name),
        hints = tidy([r.searchHints, label(r.group), r.group].join(" ")),
        text = tidy(r.description);
      let hits = 0,
        score = title === q.join(" ") ? 10000 : 0;
      for (const word of q) {
        const w = word.length > 4 ? word.replace(/s$/, "") : word;
        const points = title.includes(w)
          ? 26
          : hints.includes(w)
            ? 16
            : text.includes(w)
              ? 5
              : 0;
        score += points;
        if (points) hits++;
      }
      return {
        r,
        score: score + hits * 12 + (hits === q.length ? 60 : 0),
        hits,
      };
    })
    .filter((x) => x.hits >= Math.ceil(q.length / 2))
    .sort((a, b) => b.score - a.score)
    .map((x) => x.r);
  const result = $("results");
  result.replaceChildren();
  if (!list.length)
    result.append(
      node("p", rows.length ? "No matches. Try a different keyword or collection." : "No entries published in this section yet.", "empty"),
    );
  for (const r of list) {
    const button = node("button", undefined, "row"),
      info = node("span", undefined, "info");
    const title = node("span", r.name, "name");
    info.append(title, node("span", r.description.split("\n")[0], "desc"));
    button.append(info, tag(r), node("span", "›", "arrow"));
    button.onclick = () => inspect(r);
    result.append(button);
  }
}
function switchMode(next) {
  mode = next;
  for (const m of ["skills", "tools"])
    $(m).setAttribute("aria-pressed", String(m === mode));
  rows = mode === "skills" ? data.skills : data.tools;
  const groups = $("group");
  groups.replaceChildren(
    new Option(mode === "skills" ? "All collections" : "All providers", ""),
  );
  [...new Set(rows.map((r) => r.group))]
    .sort((a, b) => label(a).localeCompare(label(b)))
    .forEach((k) => groups.add(new Option(label(k), k)));
  $("q").value = "";
  $("q").placeholder = "Search " + mode;
  render();
}
$("connect").onclick = connect;
document.addEventListener("keydown", (e) => {
  if (
    !panel.open &&
    e.key === "/" &&
    e.target !== $("q") &&
    !e.metaKey &&
    !e.ctrlKey
  ) {
    e.preventDefault();
    $("q").focus();
  }
});
async function start() {
  const res = await fetch("/catalog.json");
  if (!res.ok) throw Error();
  data = await res.json();
  data.tools = data.servers.flatMap((s) =>
    s.tools.map((t) => ({ ...t, group: s.name, domain: s.domain })),
  );
  $("totals").textContent =
    data.skills.length +
    " skills · " +
    data.tools.length +
    " tools from " +
    data.servers.length +
    " MCP servers";
  $("state").textContent = "Catalog online";
  $("state").className = "ready";
  $("version").textContent =
    "Updated " +
    new Date(data.created).toLocaleString() +
    " · " +
    data.revision.slice(0, 8);
  $("q").oninput = render;
  $("group").onchange = render;
  $("skills").onclick = () => switchMode("skills");
  $("tools").onclick = () => switchMode("tools");
  switchMode(data.skills.length || !data.tools.length ? "skills" : "tools");
}
start().catch(() => {
  $("state").textContent = "Catalog unavailable";
  $("results").append(
    node(
      "p",
      "Unable to read the catalog. Check the connection and reload.",
      "empty",
    ),
  );
});
