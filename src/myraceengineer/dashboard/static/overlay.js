// Schmale Anzeige mit durchsichtigem Hintergrund, z. B. als "Web Dashboard" in OpenKneeboard (VR).
import { applyStatic, t } from "/i18n.js";

const $ = (id) => document.getElementById(id);
const time = (s) => (s ? `${Math.floor(s / 60)}:${(s % 60).toFixed(3).padStart(6, "0")}` : "–");
const fill = (key, n) => t(key).replace("{n}", n);
const gap = (g) => (!g ? "–" : g.laps ? fill("ov.laps", g.laps) : `${Math.abs(g.gap).toFixed(1)} s`);
const car = (g) => (g ? `${g.name.split(" ").pop()}  ${gap(g)}` : "–");

function render(s) {
  const d = s.delta;
  $("delta").textContent = d == null ? "–" : `${d > 0 ? "+" : "−"}${Math.abs(d).toFixed(2)}`;
  $("delta").className = d == null ? "" : d > 0 ? "slow" : "fast";
  const p = s.gaps?.class_position || s.gaps?.position;
  $("pos").textContent = p ? `P${p}` : "";
  $("lap").textContent = `${time(s.last_lap)}  /  ${time(s.best_lap)}`;
  const f = s.fuel;
  $("fuel").textContent = !f ? "–" : [`${f.level.toFixed(1)} l`, f.laps_left && fill("ov.laps", f.laps_left.toFixed(1)),
    f.to_add > 0 && `+${Math.ceil(f.to_add)} l`].filter(Boolean).join("  ");
  $("ahead").textContent = car(s.gaps?.ahead);
  $("behind").textContent = car(s.gaps?.behind);
  const fr = s.friend;  // Freund und Stintplan nur, wenn es sie gibt und sie eingeschaltet sind
  $("friend-row").hidden = !fr;
  if (fr) {
    $("friend-name").textContent = fr.name;
    $("friend").textContent = [fr.position && `P${fr.position}`, fr.gap != null && fill(fr.gap > 0 ? "ov.friendAhead" : "ov.friendBehind", Math.abs(fr.gap).toFixed(1)),
      fr.last && time(fr.last)].filter(Boolean).join("  ");
  }
  const plan = s.stints;
  $("stint-row").hidden = plan?.next_in == null;
  if (plan?.next_in != null) {
    $("stint").textContent = [`${Math.ceil(plan.next_in / 60)} min`, plan.next_driver?.split(" ")[0]].filter(Boolean).join("  ");
  }
  const said = s.callouts?.[0];
  $("say").hidden = !said || Date.now() / 1000 - said.time > 8;
  $("say").textContent = said?.text ?? "";
}

async function poll() {
  try {
    render(await (await fetch("/api/live", { cache: "no-store" })).json());
  } catch { /* App läuft gerade nicht */ }
  setTimeout(poll, 250);
}
applyStatic();
poll();
