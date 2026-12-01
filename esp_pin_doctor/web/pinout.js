// The pinout pane: every GPIO of the board, the pins the file uses (click: go to the line),
// filters and the board picker. Data comes from the plugin (u3k.onMessage).
const $ = (id) => document.getElementById(id);
const boardSelect = $("board");
const list = $("list");
const statusLine = $("status");
const filterButtons = [...document.querySelectorAll("[data-filter]")];

let data = null;
let filter = (u3k.state && u3k.state.filter) || "all";

function element(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined) el.textContent = text;
  return el;
}

function keep(row) {
  switch (filter) {
    case "used":
      return row.uses.length > 0;
    case "adc":
      return row.adc;
    case "touch":
      return row.touch;
    case "safe":
      return row.level === "ok" || row.level === "info";
    default:
      return true;
  }
}

function render() {
  for (const b of filterButtons) b.classList.toggle("on", b.dataset.filter === filter);
  list.replaceChildren();
  if (!data) return;
  const used = data.rows.filter((r) => r.uses.length).length;
  statusLine.textContent = data.micropython
    ? `${data.file}: ${used} pin(s) used` + (data.from_comment ? " · board from # board:" : "")
    : `${data.file}: not a MicroPython file (no import of machine)`;
  for (const row of data.rows.filter(keep)) {
    const el = element("div", `pin ${row.level}` + (row.uses.length ? " used" : ""));
    const head = element("div", "head");
    head.append(element("span", "gpio", `GPIO ${row.gpio}`));
    for (const t of row.tags) {
      head.append(element("span", `tag ${t.severity === "info" ? "" : t.severity}`, t.tag));
    }
    el.append(head);
    el.append(element("div", "caps", row.caps.join(" · ")));
    for (const n of row.notes) el.append(element("div", "note", n.text));
    if (row.uses.length) {
      const uses = element("div", "uses");
      for (const u of row.uses) {
        const a = element("a", "", `line ${u.line + 1}: ${u.role}`);
        a.addEventListener("click", () => u3k.post({ kind: "goto", line: u.line }));
        uses.append(a);
      }
      el.append(uses);
    }
    list.append(el);
  }
}

u3k.onMessage((msg) => {
  if (!msg || msg.kind !== "board") return;
  data = msg;
  boardSelect.replaceChildren(
    ...msg.boards.map((b) => {
      const o = element("option", "", b.name);
      o.value = b.id;
      return o;
    }),
  );
  boardSelect.value = msg.board.id;
  render();
});

boardSelect.addEventListener("change", () => u3k.post({ kind: "board", id: boardSelect.value }));
for (const b of filterButtons) {
  b.addEventListener("click", () => {
    filter = b.dataset.filter;
    u3k.setState({ filter });
    render();
  });
}
u3k.post({ kind: "ready" });
