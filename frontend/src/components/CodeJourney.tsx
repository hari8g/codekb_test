import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, SpaceSummary } from "../api/client";
import "./CodeJourney.css";

interface Station {
  id: string;
  title: string;
  seen: string;
  file: string;
  fn: string;
  side?: boolean;
  missed?: boolean;
  mark?: string;
  note?: string;
}

interface Scene {
  id: string;
  label: string;
  steps: Station[];
}

interface Story {
  key: string;
  title: string;
  blurb: string;
  scenes: Scene[];
}

interface Indexed {
  name?: string;
  type?: string;
  file_path?: string;
  line_number?: number;
  end_line_number?: number;
}

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => setReduced(media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  return reduced;
}

function leaf(name: string): string {
  const tail = name.split("::").pop() || name;
  return tail.split(".").pop() || tail;
}

function relativePath(spaceId: string, filePath: string): string {
  const marker = `${spaceId}/`;
  const at = filePath.indexOf(marker);
  return (at >= 0 ? filePath.slice(at + marker.length) : filePath).replace(/^\/+/, "");
}

function owns(component: Indexed, fn: string): boolean {
  return leaf(String(component.name || "")) === fn && component.type !== "constant";
}

function locate(components: Indexed[], spaceId: string, fn: string, fallback: string): string {
  const found = components.find((component) => owns(component, fn));
  return found?.file_path ? relativePath(spaceId, found.file_path) : fallback;
}

function span(components: Indexed[], fn: string): number {
  const found = components.find((component) => owns(component, fn));
  if (!found) return 0;
  const start = Number(found.line_number) || 1;
  const end = Number(found.end_line_number) || start;
  return Math.max(1, end - start + 1);
}

function has(components: Indexed[], fn: string): boolean {
  return components.some((component) => owns(component, fn));
}

function station(components: Indexed[], spaceId: string, step: Omit<Station, "file"> & { file?: string }, fallback: string): Station {
  return { ...step, file: step.file || locate(components, spaceId, step.fn, fallback) };
}

function clockStory(components: Indexed[], spaceId: string): Story | null {
  if (!has(components, "boot") || !has(components, "syncWithServer") || !has(components, "drawClock")) return null;
  const clock = locate(components, spaceId, "boot", "public/clock.js");
  const teams = locate(components, spaceId, "getTeamThemeProfile", "public/team-profiles.js");
  const watch: Station[] = [
    station(components, spaceId, { id: "boot", title: "Open the clock", seen: "The page sets up the face and starts the loop.", fn: "boot" }, clock),
    station(components, spaceId, { id: "sync", title: "Ask for the time", seen: "It fetches /api/time and corrects the clock’s drift.", fn: "syncWithServer", note: "This repeats every 30 seconds. If the server is down, the face is marked offline." }, clock),
    station(components, spaceId, { id: "now", title: "Read the corrected time", seen: "Local time plus the server offset.", fn: "now" }, clock),
    station(components, spaceId, { id: "draw", title: "Draw the face", seen: "Hands, markers, and the dial are painted.", fn: "drawClock" }, clock),
    station(components, spaceId, { id: "digits", title: "Update the digits", seen: "The numbers beside the face change with the time.", fn: "updateDigital" }, clock),
    station(components, spaceId, { id: "tick", title: "Draw the next frame", seen: "The browser is asked for another frame.", fn: "tick" }, clock),
  ];
  const scenes: Scene[] = [{ id: "watch", label: "The clock runs", steps: watch }];
  if (has(components, "pollChime") && has(components, "playChimes")) {
    scenes.push({
      id: "chime",
      label: "The hour strikes",
      steps: [
        station(components, spaceId, { id: "poll", title: "Ask if it should ring", seen: "Every two seconds it asks /api/chime.", fn: "pollChime", note: "Nothing rings when sound is off." }, clock),
        station(components, spaceId, { id: "chimes", title: "Ring the bell", seen: "One strike for each hour, up to 12.", fn: "playChimes" }, clock),
        station(components, spaceId, { id: "tone", title: "Sound one note", seen: "A tone that falls from a high note to a low one.", fn: "playTone" }, clock),
      ],
    });
  }
  if (has(components, "getTeamThemeProfile")) {
    scenes.push({
      id: "team",
      label: "Pick a team",
      steps: [
        station(components, spaceId, { id: "profile", title: "Choose a team", seen: "France is the kit used when none is chosen.", fn: "getTeamThemeProfile" }, teams),
        station(components, spaceId, { id: "utils", title: "Build the watch face", seen: "Colours, labels, and angles come from that kit.", fn: "createWatchfaceUtils" }, clock),
        station(components, spaceId, { id: "face", title: "Paint the dial", seen: "The face is drawn in the team’s colours.", fn: "drawFace" }, clock),
      ],
    });
  }
  return {
    key: "clock",
    title: "How the clock moves",
    blurb: "Follow one frame of the pendulum clock. Pause it, or see the hour strike.",
    scenes,
  };
}

function shopStory(components: Indexed[], spaceId: string): Story | null {
  if (!has(components, "checkout") || !has(components, "place_order")) return null;
  const step = (id: string, title: string, seen: string, fn: string, fallback: string, extra: Partial<Station> = {}): Station =>
    station(components, spaceId, { id, title, seen, fn, ...extra }, fallback);
  const pay: Station[] = [
    step("pay", "Press Pay", "The shopper pays for the cart.", "checkout", "api/checkout_controller.py", { note: "An empty cart never gets this far: Pay stops and says the cart is empty." }),
    step("order", "Place the order", "The cart is checked, then the order starts.", "place_order", "services/order_service.py"),
    step("stock", "Hold the stock", "Those items are set aside.", "reserve_stock", "services/inventory_service.py"),
    step("card", "Charge the card", "The card is charged for the total.", "charge_card", "services/payment_service.py"),
    step("receipt", "Send the receipt", "A receipt goes to the shopper.", "send_receipt", "services/notify.py"),
    step("done", "Order confirmed", "The shopper sees the new order.", "checkout", "api/checkout_controller.py"),
  ];
  const scenes: Scene[] = [{ id: "pay", label: "Shopper pays", steps: pay }];
  if (has(components, "release")) {
    scenes.push({
      id: "declined",
      label: "Card declined",
      steps: [
        ...pay.slice(0, 4),
        step("release", "Return the stock", "The card was declined, so the items go back.", "release", "services/inventory_service.py", { side: true, mark: "×", note: "Pay then stops and tells the shopper the card was declined." }),
        { ...pay[4], missed: true, mark: "5" },
        { ...pay[5], missed: true, mark: "6" },
      ],
    });
  }
  if (has(components, "expire_carts")) {
    scenes.push({
      id: "night",
      label: "Nightly cleanup",
      steps: [step("expire", "Cancel unpaid carts", "Carts left unpaid for 30 minutes are dropped.", "expire_carts", "utils/tasks.py")],
    });
  }
  return {
    key: "shop",
    title: "How a shopper moves through the code",
    blurb: "Follow one purchase through the code. Pause it, or see what happens when the card is declined.",
    scenes,
  };
}

function words(name: string): string {
  const spaced = name.replace(/_/g, " ").replace(/([a-z0-9])([A-Z])/g, "$1 $2");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

function sample<T>(items: T[], count: number): T[] {
  if (items.length <= count) return items;
  const picked: T[] = [];
  for (let i = 0; i < count; i += 1) picked.push(items[Math.round((i * (items.length - 1)) / (count - 1))]);
  return picked;
}

function genericStory(components: Indexed[], spaceId: string, spaceName: string): Story {
  const functions = components
    .filter((component) => component.type === "function" && component.file_path && component.name)
    .map((component) => ({
      component,
      fn: leaf(String(component.name)),
      file: relativePath(spaceId, String(component.file_path)),
      line: Number(component.line_number) || 0,
    }))
    .filter((item) => !item.file.includes("node_modules/") && !item.file.includes("__MACOSX") && (item.component.name || "").split("::").pop()!.split(".").length <= 2);
  const byFile = new Map<string, typeof functions>();
  for (const item of functions) {
    const list = byFile.get(item.file) || [];
    list.push(item);
    byFile.set(item.file, list);
  }
  const files = [...byFile.entries()].sort((a, b) => b[1].length - a[1].length);
  const scenes: Scene[] = files.slice(0, 3).map(([file, items], at) => {
    const ordered = [...items].sort((a, b) => a.line - b.line);
    const chosen = sample(ordered, 6);
    return {
      id: `file-${at}`,
      label: file.split("/").pop() || file,
      steps: chosen.map((item, index) => ({
        id: `${item.fn}-${index}`,
        title: words(item.fn),
        seen: `This runs in ${file.split("/").pop()}.`,
        file,
        fn: item.fn,
      })),
    };
  });
  return {
    key: `generic:${spaceId}:${files[0]?.[0] || "empty"}`,
    title: `How ${spaceName} moves`,
    blurb: scenes.length ? "Follow the functions in this repository, in the order they sit in the file." : "This repository has no functions to follow yet.",
    scenes,
  };
}

function storyFor(components: Indexed[], spaceId: string, spaceName: string): Story {
  return clockStory(components, spaceId) || shopStory(components, spaceId) || genericStory(components, spaceId, spaceName);
}

export default function CodeJourney({ spaces }: { spaces: SpaceSummary[] }) {
  const navigate = useNavigate();
  const reduced = useReducedMotion();
  const ready = useMemo(
    () => [...spaces]
      .filter((space) => (space.component_count ?? 0) > 0 || space.status === "READY")
      .sort((a, b) => (b.created_at || "").localeCompare(a.created_at || "")),
    [spaces],
  );
  const newest = ready[0]?.space_id ?? "";
  const [spaceId, setSpaceId] = useState(newest);
  const [picked, setPicked] = useState(false);
  const [scene, setScene] = useState("");
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [pinned, setPinned] = useState<string | null>(null);
  const [marker, setMarker] = useState(8);
  const railRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    if (!picked || !ready.some((space) => space.space_id === spaceId)) setSpaceId(newest);
  }, [newest, picked, ready, spaceId]);

  const { data: components = [] } = useQuery({
    queryKey: ["journey", spaceId],
    queryFn: () => api.listComponents(spaceId),
    enabled: Boolean(spaceId),
  });

  const spaceName = ready.find((space) => space.space_id === spaceId)?.space_name || "this repository";
  const story = useMemo(
    () => storyFor(components as Indexed[], spaceId, spaceName),
    [components, spaceId, spaceName],
  );
  const steps = story.scenes.find((item) => item.id === scene)?.steps ?? story.scenes[0]?.steps ?? [];
  const cut = steps.findIndex((step) => step.missed);
  const liveCount = Math.max(1, cut === -1 ? steps.length : cut);
  const current = steps[Math.min(index, Math.max(steps.length - 1, 0))];
  const upcoming = index + 1 < liveCount ? steps[index + 1] : undefined;

  useEffect(() => {
    setScene(story.scenes[0]?.id ?? "");
    setIndex(0);
    setPinned(null);
  }, [spaceId, story.key]);

  useLayoutEffect(() => {
    const rail = railRef.current;
    const numbers = rail?.querySelectorAll(".journey-num");
    const num = numbers?.[Math.min(index, Math.max(steps.length - 1, 0))] as HTMLElement | undefined;
    if (!rail || !num) return;
    const railBox = rail.getBoundingClientRect();
    const numBox = num.getBoundingClientRect();
    setMarker(numBox.top - railBox.top + numBox.height / 2 - 12);
  }, [index, scene, steps.length, components.length]);

  useEffect(() => {
    if (!playing || reduced || steps.length < 2) return;
    const timer = window.setInterval(() => {
      setIndex((value) => (value + 1) % liveCount);
    }, 1400);
    return () => window.clearInterval(timer);
  }, [playing, reduced, liveCount, steps.length]);

  if (!spaceId || !current) return null;

  const choose = (id: string) => {
    setPlaying(false);
    setPinned(id);
    const at = steps.findIndex((step) => step.id === id);
    if (at >= 0) setIndex(at);
  };

  return (
    <div className="journey">
      <div className="journey-bar">
        <div>
          <p className="journey-kicker">{story.title}</p>
          <strong>{current.title}</strong>
          <p>{upcoming ? `Next: ${upcoming.title}` : "This is the end of this path."}</p>
        </div>
        <button
          type="button"
          className="journey-play"
          aria-pressed={reduced ? undefined : playing}
          onClick={() => {
            if (reduced) {
              setIndex((value) => (value + 1) % liveCount);
              return;
            }
            setPlaying((value) => !value);
          }}
        >
          {reduced ? "Next step" : playing ? "Pause" : "Play"}
        </button>
      </div>

      {ready.length > 1 && (
        <div className="journey-scenes" role="tablist" aria-label="Which repository to follow">
          {ready.map((item) => (
            <button
              key={item.space_id}
              type="button"
              role="tab"
              aria-selected={item.space_id === spaceId}
              className={item.space_id === spaceId ? "is-on" : ""}
              onClick={() => { setPicked(true); setSpaceId(item.space_id); setPlaying(true); }}
            >
              {item.space_name || item.space_id}
            </button>
          ))}
        </div>
      )}

      {story.scenes.length > 1 && (
        <div className="journey-scenes" role="tablist" aria-label="Which path to follow">
          {story.scenes.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={scene === item.id}
              className={scene === item.id ? "is-on" : ""}
              onClick={() => { setScene(item.id); setIndex(0); setPinned(null); setPlaying(true); }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}

      <ol
        ref={railRef}
        className="journey-rail"
        style={{ ["--mark" as string]: `${marker}px`, ["--n" as string]: String(steps.length) }}
      >
        <span className="journey-token" aria-hidden="true" />
        {steps.map((step, at) => {
          const state = step.missed && at !== index ? "missed" : at < index ? "done" : at === index ? "now" : "ahead";
          const lines = span(components as Indexed[], step.fn);
          return (
            <li key={step.id} className={`journey-stop is-${state}${step.side ? " is-side" : ""}`} style={{ animationDelay: `${Math.min(at * 60, 420)}ms` }}>
              <button type="button" onClick={() => choose(step.id)} aria-current={state === "now" ? "step" : undefined}>
                <span className="journey-num">{step.mark ?? String(at + 1)}</span>
                <span className="journey-copy">
                  <b>{step.title}</b>
                  <small>{step.seen}</small>
                  <em>{step.file}{lines ? ` · ${lines} lines` : ""}</em>
                </span>
              </button>
            </li>
          );
        })}
      </ol>

      {pinned && (
        <div className="journey-detail">
          <div>
            <strong>{current.fn}()</strong>
            <span>{current.file}</span>
            <p>
              {current.seen}
              {current.note ? ` ${current.note}` : ""}
              {current.missed ? " This step does not run on this path." : ""}
            </p>
          </div>
          <button type="button" onClick={() => navigate(`/spaces/${spaceId}`)}>Open repository</button>
        </div>
      )}
    </div>
  );
}
