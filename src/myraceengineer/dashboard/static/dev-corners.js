// Kurvennamen anhören, siehe cornertest.py
const $ = (id) => document.getElementById(id);
const TITLE = -1;  // an Stelle einer Kurve: der Name der Strecke
let timer = 0, buttons = new Map();

const say = (text, error = false) => { $("corners-state").textContent = text; $("corners-state").className = error ? "error-text" : "muted small"; };

async function call(path, body) {
  const res = await fetch(path, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error);
  return data;
}
const guarded = (fn) => (...args) => fn(...args).catch((err) => say(err instanceof TypeError ? "Keine Verbindung zur App" : err.message, true));

/** Markiert, was gerade zu hören ist; fragt nur nach, solange gesprochen wird. */
const follow = guarded(async () => {
  clearTimeout(timer);
  const s = await call("/api/corners/status");
  const here = s.track === $("corners-track").value;
  for (const [i, b] of buttons) b.classList.toggle("is-now", here && s.now === i);
  $("corners-stop").disabled = !s.playing;
  if (s.error) say(s.error, true);
  clearTimeout(timer);
  if (s.playing) timer = setTimeout(follow, 200);
});

const play = guarded(async (corner) => {
  say("");
  await call("/api/corners", { action: "play", track: $("corners-track").value, corner });
  await follow();
});

const show = guarded(async () => {
  const track = $("corners-track").value;
  const { corners } = await call(`/api/corners?track=${encodeURIComponent(track)}`);
  if (track !== $("corners-track").value) return;  // inzwischen eine andere gewählt
  buttons = new Map([[TITLE, $("corners-title")]]);
  $("corners-list").replaceChildren(...corners.map(({ text, pct }, i) => {
    const li = document.createElement("li"), b = document.createElement("button"), at = document.createElement("small");
    at.textContent = `${(pct * 100).toLocaleString("de", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`;
    b.type = "button";
    b.className = "btn";
    b.disabled = !text;
    b.append(text || "ohne Namen", at);
    b.addEventListener("click", () => play(i));
    buttons.set(i, b);
    li.append(b);
    return li;
  }));
  say(`${corners.length} Kurven. Die Prozentzahl sagt, wo auf der Runde die Kurve anfängt.`);
  await follow();
});

guarded(async () => {
  const { tracks, chosen } = await call("/api/corners");
  $("corners-track").replaceChildren(...tracks.map(({ id, title, variant }) => new Option(variant ? `${title} (${variant})` : title, id)));
  if (chosen) $("corners-track").value = chosen;
  $("corners-track").addEventListener("change", async () => {
    await guarded(() => call("/api/corners", { action: "stop" }))();
    show();
  });
  $("corners-all").addEventListener("click", () => play(null));
  $("corners-title").addEventListener("click", () => play(TITLE));
  $("corners-stop").addEventListener("click", guarded(async () => { await call("/api/corners", { action: "stop" }); await follow(); }));
  await show();
})();
