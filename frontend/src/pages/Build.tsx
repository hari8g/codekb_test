import { useEffect, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import ProgressBar from "@cloudscape-design/components/progress-bar";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import Textarea from "@cloudscape-design/components/textarea";
import { api, SpaceSummary } from "../api/client";

type Row = Record<string, any>;

const BUDGETS = [
  { value: "4000", label: "Small", description: "A focused change in one place" },
  { value: "8000", label: "Usual", description: "Enough for most tasks" },
  { value: "16000", label: "Several files", description: "The change reaches more than one file" },
  { value: "32000", label: "Wide", description: "A large or unfamiliar area of the code" },
];
const EXAMPLES = [
  { label: "Retry a timeout", text: "Fix charge_card so a card network timeout is retried once, and add a test for it" },
  { label: "Add a refund", text: "Add a refund_order method to OrderService" },
  { label: "Explain checkout", text: "How does checkout work?" },
  { label: "Something feels fragile", text: "This module feels fragile" },
];
const INTENT_LABEL: Record<string, string> = {
  bug_fix: "Bug fix", feature: "New feature", refactor: "Refactor", explain: "Explain",
  test: "Tests", config: "Configuration", review: "Review", other: "Other",
};
const BRANCH_TEXT: Record<string, string> = {
  single: "One reading clearly leads, so its retrieval policy is used on its own.",
  blended: "More than one reading is plausible, so their retrieval policies are blended by weight.",
  probe: "The wording alone was too even to call, so each reading was checked against names in the repository and re-weighted.",
  clarify: "Still too even after checking the repository. A general pack is compiled and one question is offered.",
};
const KIND_LABEL: Record<string, string> = {
  anchor: "Code this task is about", callees: "What it calls", callers: "What calls it",
  siblings: "Neighbouring code", tests: "Existing tests", overview: "Background", history: "Recent history",
};
const KIND_ORDER = ["anchor", "callees", "callers", "siblings", "tests", "overview", "history"];

const mono = { fontFamily: "Monaco, Menlo, Consolas, monospace", fontSize: 12, wordBreak: "break-all" as const };
const consoleFont = { fontFamily: "Monaco, Menlo, Consolas, monospace", fontSize: 12, lineHeight: 1.45 };

function titleOf(text: string): string {
  const line = (text || "Untitled job").replace(/\s+/g, " ").trim();
  return line.length > 88 ? line.slice(0, 86) + "…" : line;
}

function when(ts: number): string {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function jobState(status: string): { type: "success" | "error" | "in-progress"; label: string } {
  if (status === "completed") return { type: "success", label: "Finished" };
  if (status === "running") return { type: "in-progress", label: "Running" };
  return { type: "error", label: "Failed" };
}

function readingOf(route: Row): string {
  const top = route.ranked?.[0];
  const label = top ? (INTENT_LABEL[top.intent] ?? top.intent) : "a change";
  if (route.branch === "clarify") return "This could mean more than one thing.";
  if ((route.units?.length ?? 0) > 1) return `This has ${route.units.length} parts. The strongest reading is ${label.toLowerCase()}.`;
  return `This looks like a ${label.toLowerCase()}.`;
}

function DiffText({ text }: { text: string }) {
  return (
    <div>
      {text.split("\n").map((line, i) => {
        const color = line.startsWith("+++") || line.startsWith("---") ? "#9aa0a6"
          : line.startsWith("+") ? "#8fdfb0"
          : line.startsWith("-") ? "#ffb4b4"
          : line.startsWith("diff ") || line.startsWith("@@") ? "#9ecbff"
          : "#c8c8c8";
        return <div key={i} style={{ color, whiteSpace: "pre-wrap" }}>{line || " "}</div>;
      })}
    </div>
  );
}

function LiveConsole({ lines, running }: { lines: Row[]; running: boolean }) {
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = scroller.current;
    if (el && running) el.scrollTop = el.scrollHeight;
  }, [lines, running]);
  return (
    <div className="riaf-console" style={{ background: "#10141a", color: "#f2f5f8" }}>
      <div style={{ ...consoleFont, display: "flex", justifyContent: "space-between", padding: "8px 12px", borderBottom: "1px solid #2c2c2c" }}>
        <span>Claude Code</span>
        <span style={{ color: running ? "#8fdfb0" : "#9aa0a6" }}>{running ? "live" : "session"}</span>
      </div>
      <div ref={scroller} style={{ ...consoleFont, maxHeight: 520, overflow: "auto", padding: 12 }}>
        {lines.length === 0 && <div style={{ color: "#9aa0a6" }}>{running ? "Waiting for Claude Code…" : "No session output."}</div>}
        {lines.map((line, i) => (
          <div key={i} style={{ marginBottom: 8 }}>
            {line.kind === "tool" && <div style={{ color: "#9ecbff" }}>● {line.text}</div>}
            {line.kind === "status" && <div style={{ color: "#9aa0a6" }}>· {line.text}</div>}
            {(line.kind === "text" || line.kind === "result") && <div style={{ whiteSpace: "pre-wrap" }}>{line.text}</div>}
            {line.kind === "diff" && <DiffText text={line.text} />}
          </div>
        ))}
      </div>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <Box variant="awsui-key-label">{label}</Box>
      <div>{children}</div>
    </div>
  );
}

export default function Build() {
  const [spaces, setSpaces] = useState<SpaceSummary[]>([]);
  const [spaceId, setSpaceId] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [budget, setBudget] = useState("8000");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pack, setPack] = useState<Row | null>(null);
  const [prompt, setPrompt] = useState("");
  const [copied, setCopied] = useState(false);
  const [claude, setClaude] = useState<Row | null>(null);
  const [jobs, setJobs] = useState<Row[]>([]);
  const [run, setRun] = useState<Row | null>(null);
  const [live, setLive] = useState<Row | null>(null);
  const [reading, setReading] = useState(false);
  const timer = useRef<number | null>(null);
  const prior = useRef<Record<string, number> | null>(null);

  useEffect(() => {
    api.listSpaces().then((all) => {
      const ready = all.filter((s) => s.status === "READY");
      setSpaces(ready);
      if (ready.length) setSpaceId((current) => current ?? ready[0].space_id);
    }).catch((e) => setError(String(e.message ?? e)));
    api.riafClaudeCode().then(setClaude).catch(() => setClaude(null));
  }, []);

  useEffect(() => {
    if (!spaceId) return;
    let cancel = false;
    api.riafRuns(spaceId).then(async (list) => {
      if (cancel) return;
      setJobs(list);
      if (!list.length) {
        setRun(null);
        return;
      }
      const full = await api.riafRun(list[0].id).catch(() => null);
      if (cancel || !full) return;
      setRun((current) => (current?.status === "running" && current.id !== full.id ? current : current ?? full));
    }).catch(() => {});
    return () => { cancel = true; };
  }, [spaceId]);

  useEffect(() => {
    if (!run || run.status !== "running" || !spaceId) return;
    timer.current = window.setInterval(async () => {
      const [latest, list] = await Promise.all([
        api.riafRun(run.id).catch(() => null),
        api.riafRuns(spaceId).catch(() => null),
      ]);
      if (latest) setRun(latest);
      if (list) setJobs(list);
    }, 1000);
    return () => { if (timer.current) window.clearInterval(timer.current); };
  }, [run?.id, run?.status, spaceId]);

  useEffect(() => {
    prior.current = null;
    setLive(null);
  }, [spaceId]);

  useEffect(() => {
    const trimmed = text.trim();
    const words = trimmed.split(/\s+/).filter(Boolean);
    if (!spaceId || words.length < 2) {
      prior.current = null;
      setLive(null);
      setReading(false);
      return;
    }
    let cancel = false;
    setReading(true);
    const handle = window.setTimeout(async () => {
      try {
        const quick = await api.riafIntent(spaceId, trimmed, prior.current, false);
        if (cancel) return;
        prior.current = quick.route.probabilities;
        setLive(quick.route);
        if (quick.route.confidence === "high") return;
        const full = await api.riafIntent(spaceId, trimmed, prior.current, true);
        if (cancel) return;
        prior.current = full.route.probabilities;
        setLive(full.route);
      } catch {
        if (!cancel) setLive(null);
      } finally {
        if (!cancel) setReading(false);
      }
    }, 160);
    return () => {
      cancel = true;
      window.clearTimeout(handle);
    };
  }, [text, spaceId]);

  const compile = async () => {
    if (!spaceId || !text.trim()) return;
    setBusy(true); setError(null); setCopied(false);
    try {
      const result = await api.riafCompile(spaceId, text.trim(), parseInt(budget, 10));
      setPack(result.pack); setPrompt(result.prompt);
    } catch (e: any) {
      setError(String(e.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(prompt);
      setCopied(true);
    } catch {
      setError("Copying was blocked by the browser. Select the prompt text and copy it by hand.");
    }
  };

  const openJob = async (id: string) => {
    const full = await api.riafRun(id).catch((e) => {
      setError(String(e.message ?? e));
      return null;
    });
    if (full) setRun(full);
  };

  const build = async () => {
    if (!pack || !spaceId) return;
    setError(null);
    try {
      const started = await api.riafBuild(pack.id);
      const request = text.trim() || pack.request || "";
      setRun({ id: started.run_id, status: "running", space_id: spaceId, detail: { step: "queued", request, console: [] } });
      setJobs((current) => [
        { id: started.run_id, status: "running", ts: Date.now() / 1000, request, files: 0, space_id: spaceId },
        ...current.filter((job) => job.id !== started.run_id),
      ]);
    } catch (e: any) {
      setError(String(e.message ?? e));
    }
  };

  const route: Row | undefined = pack?.route;
  const byKind: Row = pack?.budget?.by_kind ?? {};
  const detail: Row = run?.detail ?? {};
  const files: string[] = detail.changed_files ?? [];
  const included = pack ? [...new Set(pack.items.map((item: Row) => item.file).filter(Boolean))] as string[] : [];
  const finished = jobs.filter((job) => job.status === "completed").length;
  const failed = jobs.filter((job) => job.status === "failed").length;

  const forget = async (which: "one" | "completed" | "failed" | "settled", id?: string) => {
    if (!spaceId) return;
    const message = which === "one"
      ? "Delete this job and its working copy?"
      : which === "completed"
        ? `Delete ${finished} finished job${finished === 1 ? "" : "s"} and their working copies?`
        : which === "failed"
          ? `Delete ${failed} failed job${failed === 1 ? "" : "s"}?`
          : "Delete every finished and failed job? A job that is still running stays.";
    if (!window.confirm(message)) return;
    setError(null);
    try {
      if (which === "one" && id) await api.riafDeleteRun(id);
      else if (which !== "one") await api.riafDeleteRuns(spaceId, which);
      const list = await api.riafRuns(spaceId);
      setJobs(list);
      setRun((current) => {
        if (!current) return current;
        if (which === "one") return current.id === id ? null : current;
        if (current.status === "running") return current;
        if (which === "completed" && current.status !== "completed") return current;
        if (which === "failed" && current.status !== "failed") return current;
        return null;
      });
    } catch (e: any) {
      setError(String(e.message ?? e));
    }
  };
  const step = !pack ? 1 : run?.status === "running" ? 3 : 2;
  const state = run ? jobState(run.status) : null;

  return (
    <SpaceBetween size="l">
      <Header
        variant="h1"
        description="Describe a change in ordinary words. RIAF prepares a prompt. You can copy it, or let Claude Code make the change. Finished jobs stay in the list."
      >
        Build a change
      </Header>

      {error && <Alert type="error" dismissible onDismiss={() => setError(null)}>{error}</Alert>}

      <ol className="riaf-steps">
        <li className={step === 1 ? "is-current" : "is-done"}>1. Describe</li>
        <li className={step === 2 ? "is-current" : step > 2 ? "is-done" : ""}>2. Check the prompt</li>
        <li className={step === 3 ? "is-current" : ""}>3. Send it</li>
      </ol>

      <div className="riaf-build">
        <SpaceBetween size="l">
          <Container header={<Header variant="h2">What should change?</Header>}>
            <SpaceBetween size="m">
              <ColumnLayout columns={2}>
                <FormField label="Repository" description="The code this change is for.">
                  <Select
                    selectedOption={spaceId ? { value: spaceId, label: spaces.find((s) => s.space_id === spaceId)?.space_name ?? spaceId } : null}
                    options={spaces.map((s) => ({ value: s.space_id, label: s.space_name ?? s.space_id }))}
                    onChange={({ detail: d }) => {
                      setSpaceId(d.selectedOption.value ?? null);
                      setPack(null); setPrompt(""); setRun(null); setJobs([]);
                    }}
                    placeholder="Choose a repository"
                    empty="No repositories yet. Create a space first."
                  />
                </FormField>
                <FormField label="How much code to include" description="More code helps a wide change. Less keeps the prompt focused.">
                  <Select
                    selectedOption={BUDGETS.find((b) => b.value === budget) ?? null}
                    options={BUDGETS}
                    onChange={({ detail: d }) => setBudget(d.selectedOption.value ?? "8000")}
                  />
                </FormField>
              </ColumnLayout>
              <FormField label="Describe the change" description="Name a function, class, or file if you know it. The intent updates as you type.">
                <Textarea value={text} onChange={({ detail: d }) => setText(d.value)} rows={4} placeholder="For example: Add a cart page that lists items and posts to checkout" />
              </FormField>
              {(reading || live) && (
                <div className="riaf-intent" aria-live="polite">
                  <StatusIndicator type={reading ? "in-progress" : live?.confidence === "high" ? "success" : live?.confidence === "medium" ? "info" : "warning"}>
                    {live ? readingOf(live) : "Reading the words so far"}
                  </StatusIndicator>
                  {live && (
                    <Box variant="small">
                      {live.backend === "lexicon"
                        ? "Scored from the words so far, smoothed against what you typed a moment ago."
                        : "The wording was still uncertain, so the model checked it."}
                      {live.ranked?.[0] ? ` ${Math.round(live.ranked[0].probability * 100)}% ${INTENT_LABEL[live.top] ?? live.top}.` : ""}
                    </Box>
                  )}
                  {live && (
                    <SpaceBetween size="xxs">
                      {live.ranked.filter((item: Row) => item.probability >= 0.08).slice(0, 4).map((item: Row) => (
                        <ProgressBar key={item.intent} value={Math.round(item.probability * 100)} label={INTENT_LABEL[item.intent] ?? item.label} />
                      ))}
                    </SpaceBetween>
                  )}
                  {live?.question && <Box variant="small">{live.question}</Box>}
                </div>
              )}
              <div>
                <Box variant="awsui-key-label">Or start from an example</Box>
                <SpaceBetween direction="horizontal" size="xs">
                  {EXAMPLES.map((example) => (
                    <Button key={example.label} onClick={() => setText(example.text)}>{example.label}</Button>
                  ))}
                </SpaceBetween>
              </div>
              <Button variant="primary" onClick={compile} loading={busy} disabled={!spaceId || !text.trim()}>Prepare prompt</Button>
            </SpaceBetween>
          </Container>

          {pack && route && (
            <Container
              header={
                <Header
                  variant="h2"
                  actions={
                    <SpaceBetween direction="horizontal" size="xs">
                      <Button onClick={copy}>{copied ? "Copied" : "Copy prompt"}</Button>
                      <Button variant="primary" onClick={build} disabled={!claude?.available || run?.status === "running" || pack.sufficiency.value === "ask"}>
                        Send to Claude Code
                      </Button>
                    </SpaceBetween>
                  }
                >
                  Prompt is ready
                </Header>
              }
            >
              <SpaceBetween size="m">
                <div>
                  <Box variant="p">{readingOf(route)}</Box>
                  <StatusIndicator type={route.confidence === "high" ? "success" : route.confidence === "medium" ? "info" : "warning"}>
                    {route.confidence === "high" ? "Clear reading" : route.confidence === "medium" ? "Fairly clear" : "Unclear — check the question below"}
                  </StatusIndicator>
                </div>
                {route.question && <Alert type="warning" header="This could be read more than one way">{route.question}</Alert>}
                <Alert type={pack.sufficiency.value === "sufficient" ? "success" : pack.sufficiency.value === "ask" ? "error" : "warning"}>
                  {pack.sufficiency.reason}
                </Alert>
                <div>
                  <Box variant="awsui-key-label">Code included in the prompt</Box>
                  <Box>{included.length ? included.slice(0, 8).join(", ") : "Nothing matched."}{included.length > 8 ? `, and ${included.length - 8} more` : ""}</Box>
                </div>
                {claude && !claude.available && <Alert type="info">{claude.hint ?? "Claude Code is not available from here."} You can still copy the prompt.</Alert>}
                {claude?.available && (
                  <Box variant="small">Sending runs Claude Code in a separate folder. Your own checkout is not changed, and nothing is pushed.</Box>
                )}
                <ExpandableSection headerText="How this was decided">
                  <SpaceBetween size="m">
                    <ColumnLayout columns={2}>
                      <SpaceBetween size="xs">
                        {route.ranked.filter((r: Row) => r.probability >= 0.03).map((r: Row) => (
                          <ProgressBar key={r.intent} value={Math.round(r.probability * 100)} label={INTENT_LABEL[r.intent]} />
                        ))}
                      </SpaceBetween>
                      <ColumnLayout columns={2} variant="text-grid">
                        <Fact label="Path taken"><Badge color="blue">{route.branch}</Badge> <Box variant="small" display="block">{BRANCH_TEXT[route.branch]}</Box></Fact>
                        <Fact label="Names found">{route.anchors.found.length ? route.anchors.found.map((f: Row) => f.name).join(", ") : "none"}</Fact>
                      </ColumnLayout>
                    </ColumnLayout>
                    <ColumnLayout columns={2}>
                      {KIND_ORDER.filter((k) => byKind[k] && (byKind[k].share > 0 || byKind[k].items > 0)).map((k) => (
                        <ProgressBar key={k} label={KIND_LABEL[k]} value={Math.round(byKind[k].share * 100)} additionalInfo={`${byKind[k].items} item${byKind[k].items === 1 ? "" : "s"}`} />
                      ))}
                    </ColumnLayout>
                    <Table
                      variant="embedded"
                      wrapLines
                      items={pack.items}
                      columnDefinitions={[
                        { id: "kind", header: "Kind", cell: (i: Row) => KIND_LABEL[i.kind], width: 160 },
                        { id: "item", header: "Item", cell: (i: Row) => <><span style={mono}>{i.title}</span><Box variant="small" display="block">{i.file}</Box></> },
                        { id: "why", header: "Why it is included", cell: (i: Row) => i.why },
                      ]}
                      empty={<Box textAlign="center" color="text-body-secondary">Nothing matched the request.</Box>}
                    />
                  </SpaceBetween>
                </ExpandableSection>
                <ExpandableSection headerText="Prompt text">
                  <pre style={{ ...mono, wordBreak: "normal", whiteSpace: "pre-wrap", margin: 0, padding: 12, maxHeight: 420, overflow: "auto", border: "1px solid var(--bosch-rule)" }}>{prompt}</pre>
                </ExpandableSection>
              </SpaceBetween>
            </Container>
          )}
        </SpaceBetween>

        <SpaceBetween size="l">
          <Container header={
            <Header
              variant="h2"
              counter={`(${jobs.length})`}
              description={jobs.length ? `${finished} finished${failed ? `, ${failed} failed` : ""}` : "Finished work is kept here."}
              actions={
                <SpaceBetween direction="horizontal" size="xs">
                  <Button onClick={() => forget("completed")} disabled={finished === 0}>Delete finished</Button>
                  <Button onClick={() => forget("failed")} disabled={failed === 0}>Delete failed</Button>
                  <Button onClick={() => forget("settled")} disabled={finished + failed === 0}>Delete both</Button>
                </SpaceBetween>
              }
            >
              Jobs
            </Header>
          }>
            {jobs.length === 0 ? (
              <Box color="text-body-secondary">No jobs yet. Prepare a prompt, then send it to Claude Code.</Box>
            ) : (
              <div className="riaf-jobs">
                {jobs.map((job) => {
                  const shown = jobState(job.status);
                  return (
                    <div key={job.id} className="riaf-job" aria-current={run?.id === job.id}>
                      <button type="button" className="riaf-job-open" onClick={() => openJob(job.id)}>
                        <div className="riaf-job-title">{titleOf(job.request)}</div>
                        <div className="riaf-job-meta">
                          <StatusIndicator type={shown.type}>{shown.label}</StatusIndicator>
                          {" · "}{when(job.ts)}
                          {job.files ? ` · ${job.files} file${job.files === 1 ? "" : "s"}` : ""}
                        </div>
                      </button>
                      {job.status !== "running" && (
                        <Button variant="inline-icon" iconName="remove" ariaLabel={`Delete ${titleOf(job.request)}`} onClick={() => forget("one", job.id)} />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Container>

          {run && state && (
            <Container header={<Header variant="h2" description={when(run.ts)}>{titleOf(detail.request || "This job")}</Header>}>
              <SpaceBetween size="m">
                <StatusIndicator type={state.type}>
                  {run.status === "running" ? (detail.step ? `Running: ${detail.step}` : "Running") : state.label}
                  {run.status === "failed" && detail.error ? ` — ${detail.error}` : ""}
                </StatusIndicator>
                {files.length > 0 && (
                  <div>
                    <Box variant="awsui-key-label">Files changed</Box>
                    <Box>{files.join(", ")}</Box>
                  </div>
                )}
                <LiveConsole lines={detail.console ?? []} running={run.status === "running"} />
                {detail.review && run.status !== "running" && (
                  <div>
                    <Box variant="awsui-key-label">To look at the change</Box>
                    <span style={mono}>{detail.review}</span>
                  </div>
                )}
              </SpaceBetween>
            </Container>
          )}
        </SpaceBetween>
      </div>
    </SpaceBetween>
  );
}
