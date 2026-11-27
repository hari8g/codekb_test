import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Pagination from "@cloudscape-design/components/pagination";
import ProgressBar from "@cloudscape-design/components/progress-bar";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import Tabs from "@cloudscape-design/components/tabs";
import Toggle from "@cloudscape-design/components/toggle";
import { api, SpaceSummary } from "../api/client";

type Row = Record<string, any>;

const MODE_TEXT: Record<string, string> = {
  off: "Off: the fixed rules only. Nothing is computed here.",
  observe:
    "Observe: the fixed rules still decide. Calibrated decisions are worked out and logged next to them, so you can compare without changing anything.",
  on: "On: calibrated decisions take effect. They choose which functions the cost saver skips, the order of search results, and the extra edges shown in dependency reports.",
};

const BAND_TEXT: Record<string, { text: string; type: "success" | "info" | "stopped" }> = {
  likely_relevant: { text: "Likely relevant", type: "success" },
  uncertain: { text: "Uncertain: keep", type: "info" },
  likely_irrelevant: { text: "Likely irrelevant", type: "stopped" },
};

const PAGE = 15;

function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? "n/a" : `${Math.round(value * 100)}%`;
}

function Code({ children }: { children: React.ReactNode }) {
  return <span style={{ fontFamily: "Monaco, Menlo, Consolas, monospace", fontSize: 12, wordBreak: "break-all" }}>{children}</span>;
}

function Stat({ label, value, note }: { label: string; value: React.ReactNode; note?: string }) {
  return (
    <div>
      <Box variant="awsui-key-label">{label}</Box>
      <Box fontSize="display-l" fontWeight="bold">{value}</Box>
      {note && <Box variant="small">{note}</Box>}
    </div>
  );
}

function Paged({ items, columns, empty }: { items: Row[]; columns: any[]; empty: string }) {
  const [page, setPage] = useState(1);
  const pages = Math.max(1, Math.ceil(items.length / PAGE));
  const current = Math.min(page, pages);
  return (
    <Table
      variant="embedded"
      wrapLines
      items={items.slice((current - 1) * PAGE, current * PAGE)}
      columnDefinitions={columns}
      empty={<Box textAlign="center" color="text-body-secondary">{empty}</Box>}
      pagination={
        pages > 1 ? (
          <Pagination currentPageIndex={current} pagesCount={pages} onChange={({ detail }) => setPage(detail.currentPageIndex)} />
        ) : undefined
      }
    />
  );
}

export default function Calibrated() {
  const [spaces, setSpaces] = useState<SpaceSummary[]>([]);
  const [spaceId, setSpaceId] = useState<string | null>(null);
  const [mode, setMode] = useState("observe");
  const [summary, setSummary] = useState<Row | null>(null);
  const [relevance, setRelevance] = useState<Row[]>([]);
  const [edges, setEdges] = useState<Row[]>([]);
  const [decisions, setDecisions] = useState<Row[]>([]);
  const [run, setRun] = useState<Row | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [onlyDiffs, setOnlyDiffs] = useState(false);
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [compare, setCompare] = useState<Row | null>(null);
  const [maxCommits, setMaxCommits] = useState("300");
  const timer = useRef<number | null>(null);

  useEffect(() => {
    api.listSpaces().then((all) => {
      const ready = all.filter((s) => s.status === "READY");
      setSpaces(ready);
      if (ready.length) setSpaceId((current) => current ?? ready[0].space_id);
    }).catch((e) => setError(String(e.message ?? e)));
    api.getCalibratedMode().then((m) => setMode(m.mode)).catch(() => undefined);
  }, []);

  const load = useCallback(async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      const [s, r, e, d, c] = await Promise.all([
        api.getCalibratedSummary(id),
        api.getCalibratedRelevance(id),
        api.getCalibratedEdges(id),
        api.getCalibratedDecisions(id),
        api.getCalibration(id),
      ]);
      setSummary(s); setRelevance(r); setEdges(e); setDecisions(d); setRun(c);
    } catch (err: any) {
      setError(String(err.message ?? err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setCompare(null);
    if (spaceId && mode !== "off") load(spaceId);
  }, [spaceId, mode, load]);

  // Poll while a calibration run is in progress, then reload everything once.
  useEffect(() => {
    if (!spaceId || run?.status !== "running") return;
    timer.current = window.setInterval(async () => {
      const latest = await api.getCalibration(spaceId).catch(() => null);
      if (!latest) return;
      setRun(latest);
      if (latest.status !== "running") load(spaceId);
    }, 2500);
    return () => { if (timer.current) window.clearInterval(timer.current); };
  }, [spaceId, run?.status, load]);

  const changeMode = async (next: string) => {
    setMode(next);
    await api.setCalibratedMode(next).catch((e) => setError(String(e.message ?? e)));
  };

  const runSearch = async () => {
    if (!spaceId || !query.trim()) return;
    setSearching(true);
    try {
      setCompare(await api.calibratedSearch(spaceId, query.trim()));
    } catch (err: any) {
      setError(String(err.message ?? err));
    } finally {
      setSearching(false);
    }
  };

  const startCalibration = async () => {
    if (!spaceId) return;
    await api.startCalibration(spaceId, Math.max(20, parseInt(maxCommits, 10) || 300)).catch((e) => setError(String(e.message ?? e)));
    setRun({ status: "running", report: { step: "starting" } });
  };

  const shownRelevance = useMemo(() => (onlyDiffs ? relevance.filter((r) => r.differs) : relevance), [relevance, onlyDiffs]);
  const report: Row = run?.report ?? {};
  const rel: Row | undefined = report.relevance;
  const search: Row | undefined = report.search;

  const relevanceColumns = [
    { id: "name", header: "Function", cell: (r: Row) => <Code>{r.name}</Code>, width: 280 },
    { id: "fixed", header: "Fixed score", cell: (r: Row) => `${r.fixed_score} (${r.fixed_tier})`, width: 130 },
    {
      id: "p", header: "Probability it is needed", width: 190,
      cell: (r: Row) => <ProgressBar value={Math.round(r.probability * 100)} additionalInfo={BAND_TEXT[r.band]?.text} />,
    },
    {
      id: "decision", header: "Fixed rule / calibrated", width: 190,
      cell: (r: Row) => (
        <SpaceBetween direction="horizontal" size="xs">
          <span>{r.fixed_decision} / {r.calibrated_decision}</span>
          {r.differs && <Badge color="blue">differs</Badge>}
        </SpaceBetween>
      ),
    },
    { id: "why", header: "Why", cell: (r: Row) => (r.reasons ?? []).join("; ") },
  ];

  const edgeColumns = [
    { id: "caller", header: "Caller", cell: (e: Row) => <Code>{e.caller_name}</Code>, width: 250 },
    { id: "callee", header: "Calls", cell: (e: Row) => <Code>{e.callee_name}</Code>, width: 250 },
    { id: "conf", header: "Confidence", cell: (e: Row) => pct(e.confidence), width: 110 },
    {
      id: "kind", header: "Kind", width: 150,
      cell: (e: Row) => e.kind === "probable"
        ? <StatusIndicator type="info">Added here</StatusIndicator>
        : <StatusIndicator type="warning">Doubtful</StatusIndicator>,
    },
    { id: "why", header: "Why", cell: (e: Row) => <>written as <Code>{e.call_name}</Code>; {e.reason}</> },
  ];

  const decisionColumns = [
    { id: "ts", header: "When", cell: (d: Row) => new Date(d.ts * 1000).toLocaleString(), width: 180 },
    { id: "point", header: "Decision", cell: (d: Row) => d.point, width: 110 },
    { id: "subject", header: "About", cell: (d: Row) => <Code>{String(d.subject).split("::").slice(-1)[0]}</Code> },
    { id: "value", header: "Calibrated", cell: (d: Row) => `${d.value} (${pct(d.probability)})`, width: 170 },
    { id: "fixed", header: "Fixed rule", cell: (d: Row) => d.fixed_value ?? "", width: 130 },
    { id: "backend", header: "Basis", cell: (d: Row) => (d.backend === "learned" ? "fitted to history" : "prior"), width: 140 },
  ];

  const hitList = (items: Row[], showRank: boolean) => (
    <SpaceBetween size="xs">
      {items.map((item, i) => (
        <div key={item.component_id}>
          <Box variant="code" display="block">{i + 1}. {item.name}</Box>
          <Box variant="small" display="block">
            closeness {item.similarity}
            {showRank && item.relevance !== undefined && item.relevance !== null && `, needed ${pct(item.relevance)}`}
            {showRank && item.similarity_rank && item.similarity_rank !== i + 1 && `, was #${item.similarity_rank}`}
          </Box>
        </div>
      ))}
    </SpaceBetween>
  );

  const metricRow = (label: string, m: Row | undefined, chosen: boolean) => m && {
    label, chosen, brier: m.brier, error: m.calibration_error, auc: m.ranking_auc,
  };
  const modelRows = rel ? [
    metricRow("Fixed formula, read as a probability", rel.fixed_formula_as_probability, rel.chosen === "prior"),
    metricRow("Prior, rescaled to history", rel.rescaled_prior, rel.chosen === "rescaled"),
    metricRow("Model over all signals", rel.full_model, rel.chosen === "full"),
  ].filter(Boolean) as Row[] : [];
  const chosenReliability: Row[] = rel
    ? ((rel.chosen === "rescaled" ? rel.rescaled_prior : rel.chosen === "full" ? rel.full_model : rel.fixed_formula_as_probability)?.reliability ?? [])
    : [];
  const audit: Row | undefined = rel?.skip_audit;

  return (
    <SpaceBetween size="l">
      <Header
        variant="h1"
        description="Some choices, such as which function to describe, are normally a fixed rule. Here you can see the same choice as a probability and check it against the repository's history. Leave this alone unless you want to inspect those choices."
      >
        Decision checks
      </Header>

      {error && <Alert type="error" dismissible onDismiss={() => setError(null)}>{error}</Alert>}

      <Container>
        <ColumnLayout columns={2}>
          <FormField label="Repository" description="Only repositories that are ready are listed.">
            <Select
              selectedOption={spaceId ? { value: spaceId, label: spaces.find((s) => s.space_id === spaceId)?.space_name ?? spaceId } : null}
              options={spaces.map((s) => ({ value: s.space_id, label: s.space_name ?? s.space_id, description: s.space_id }))}
              onChange={({ detail }) => setSpaceId(detail.selectedOption.value ?? null)}
              placeholder="Choose a space"
              empty="No ready spaces yet. Create one first."
            />
          </FormField>
          <FormField label="Mode" description={MODE_TEXT[mode]}>
            <SegmentedControl
              selectedId={mode}
              onChange={({ detail }) => changeMode(detail.selectedId)}
              options={[{ id: "off", text: "Off" }, { id: "observe", text: "Observe" }, { id: "on", text: "On" }]}
            />
          </FormField>
        </ColumnLayout>
      </Container>

      {mode === "off" && <Alert type="info">The calibrated layer is off. Choose Observe to compare it with the fixed rules without changing behaviour.</Alert>}
      {mode !== "off" && loading && !summary && <Box textAlign="center" padding="xxl"><Spinner size="large" /></Box>}

      {mode !== "off" && summary && (
        <>
          <Container header={<Header variant="h2" description={summary.backend === "learned" ? "Probabilities are fitted to this repository's history." : "Probabilities are a stated prior. Replay Git history on the Calibration tab to check and fit them."}>At a glance</Header>}>
            <ColumnLayout columns={4} variant="text-grid">
              <Stat label="Functions" value={summary.functions} />
              <Stat label="Fixed rule would skip" value={summary.fixed_would_skip} note="score below 25" />
              <Stat
                label="Calibrated would skip"
                value={summary.calibrated_would_skip}
                note={summary.guards?.skip && !summary.guards.skip.trusted ? "skipping switched off by calibration" : "needed 20% or less"}
              />
              <Stat label="Kept only by calibrated" value={summary.kept_by_calibrated_only} note="fixed rule skips, this keeps" />
              <Stat label="Calls the analyzer resolved" value={summary.resolved_edges} />
              <Stat label="Probable calls added" value={summary.probable_edges} note="dropped upstream as unresolved" />
              <Stat label="Resolved calls in doubt" value={summary.suspect_resolved_edges} note="linked to another class" />
              <Stat label="Uncertain functions" value={summary.bands?.uncertain ?? 0} note="kept, not skipped" />
            </ColumnLayout>
          </Container>

          <Tabs
            tabs={[
              {
                id: "relevance", label: "Relevance",
                content: (
                  <Container header={
                    <Header variant="h2" actions={<Toggle checked={onlyDiffs} onChange={({ detail }) => setOnlyDiffs(detail.checked)}>Only where the two disagree</Toggle>}
                      description="For each function: the fixed points and tier, next to the probability that a developer task will need it. Only functions at 20% or below are skipped; uncertain ones are kept.">
                      Is this function worth describing?
                    </Header>}>
                    <Paged items={shownRelevance} columns={relevanceColumns} empty="No functions." />
                  </Container>
                ),
              },
              {
                id: "edges", label: `Call edges (${edges.length})`,
                content: (
                  <Container header={<Header variant="h2" description="Calls the analyzer could not resolve and dropped are listed here with a confidence, along with resolved calls that look wrong. These confidences are a stated prior and are not yet checked against outcomes.">Does this call reach that function?</Header>}>
                    <Paged items={edges} columns={edgeColumns} empty="No probable or doubtful edges in this space." />
                  </Container>
                ),
              },
              {
                id: "search", label: "Search compare",
                content: (
                  <Container header={<Header variant="h2" description="Runs one question both ways. The calibrated order scales closeness by how likely each function is to be needed, and says how sure it is that the answer is in the list.">Fixed order against calibrated order</Header>}>
                    <SpaceBetween size="m">
                      <SpaceBetween direction="horizontal" size="xs">
                        <div style={{ minWidth: 420 }}>
                          <Input value={query} onChange={({ detail }) => setQuery(detail.value)} onKeyDown={({ detail }) => { if (detail.key === "Enter") runSearch(); }} placeholder="Ask in plain words, for example: where is the customer charged" />
                        </div>
                        <Button variant="primary" loading={searching} onClick={runSearch}>Compare</Button>
                      </SpaceBetween>
                      {compare && (
                        <>
                          <Alert type={compare.match.label === "weak" ? "warning" : compare.match.label === "strong" ? "success" : "info"}>
                            {compare.match.probability === null
                              ? "Too few results to judge how good this match is."
                              : `Match: ${compare.match.label}. Estimated chance the answer is in the top results: ${pct(compare.match.probability)} (${compare.match.backend === "learned" ? "fitted to this repository's history" : "prior, not yet checked against history"}).`}
                            {compare.match.label === "weak" && " Treat these results as a guess; the real answer may not have a description."}
                          </Alert>
                          <ColumnLayout columns={2} borders="vertical">
                            <div><Box variant="h4" padding={{ bottom: "xs" }}>Fixed order (closeness only)</Box>{hitList(compare.fixed, false)}</div>
                            <div>
                              <Box variant="h4" padding={{ bottom: "xs" }}>
                                Calibrated order{compare.reordering_in_use === false ? " (shown for comparison; not in use for this space)" : ""}
                              </Box>
                              {hitList(compare.calibrated, true)}
                            </div>
                          </ColumnLayout>
                        </>
                      )}
                    </SpaceBetween>
                  </Container>
                ),
              },
              {
                id: "calibration", label: "Calibration",
                content: (
                  <SpaceBetween size="l">
                    <Container header={<Header variant="h2" description="Each past commit is an exam: the message is the question, the functions it changed are the answer. Replaying them shows how often each rule is right, and fits the probabilities to this repository. Needs a space added by Git URL or folder path.">Replay Git history</Header>}>
                      <SpaceBetween size="m">
                        <SpaceBetween direction="horizontal" size="xs" alignItems="end">
                          <FormField label="Commits to read"><Input type="number" value={maxCommits} onChange={({ detail }) => setMaxCommits(detail.value)} /></FormField>
                          <Button variant="primary" onClick={startCalibration} disabled={run?.status === "running"}>Run calibration</Button>
                        </SpaceBetween>
                        {run?.status === "running" && <StatusIndicator type="in-progress">Running: {report.step ?? "starting"}</StatusIndicator>}
                        {run?.status === "failed" && <Alert type="error">{report.error}</Alert>}
                        {run?.status === "never_run" && <Box color="text-body-secondary">Not run yet for this space.</Box>}
                        {run?.status === "completed" && (
                          <ColumnLayout columns={4} variant="text-grid">
                            <Stat label="Commits read" value={report.commits_read} note={`over ${report.history_days} days`} />
                            <Stat label="Commits used" value={report.commits_used} note="changed at least one indexed function" />
                            <Stat label="No function change" value={report.commits_without_function_changes} note="docs, tests, config" />
                            <Stat label="Bulk commits left out" value={report.bulk_commits_excluded} />
                          </ColumnLayout>
                        )}
                      </SpaceBetween>
                    </Container>

                    {run?.status === "completed" && rel && (
                      <Container header={<Header variant="h2" description={rel.target ? `What is predicted: ${rel.target}.` : undefined}>Relevance: how the rules scored</Header>}>
                        <SpaceBetween size="m">
                          <Alert type={rel.status === "calibrated" ? "success" : "info"}>{rel.note}</Alert>
                          {rel.skipping && (
                            <Alert type={summary.guards?.skip?.trusted === false ? "warning" : "success"}>{rel.skipping}</Alert>
                          )}
                          {audit && (
                            <>
                              <Box variant="h4">Of the functions each rule would skip, how many were changed afterwards?</Box>
                              <Table variant="embedded" items={[
                                { rule: "Fixed rule (score below 25)", ...audit.fixed_rule },
                                { rule: "Calibrated, before fitting (prior)", ...audit.prior },
                                { rule: "Calibrated, after fitting", ...audit.chosen },
                              ]} columnDefinitions={[
                                { id: "rule", header: "Rule", cell: (r: Row) => r.rule },
                                { id: "skip", header: "Would skip", cell: (r: Row) => r.would_skip },
                                { id: "changed", header: "Changed afterwards", cell: (r: Row) => r.later_changed },
                                { id: "share", header: "Share wrongly skipped", cell: (r: Row) => pct(r.later_changed_share) },
                              ]} />
                              <Box variant="small">Fitted on {rel.fitted_on.commits} older commits ({pct(rel.fitted_on.base_rate)} of functions changed), scored on {rel.scored_on.commits} newer commits ({pct(rel.scored_on.base_rate)} changed). When the newer period is busier, every rule under-predicts.</Box>
                            </>
                          )}
                          {modelRows.length > 0 && (
                            <>
                              <Box variant="h4">Scores on the newer half (lower error is better)</Box>
                              <Table variant="embedded" items={modelRows} columnDefinitions={[
                                { id: "label", header: "Rule", cell: (r: Row) => <>{r.label} {r.chosen && <Badge color="green">in use</Badge>}</> },
                                { id: "brier", header: "Overall error (Brier)", cell: (r: Row) => r.brier },
                                { id: "error", header: "Calibration error", cell: (r: Row) => pct(r.error) },
                                { id: "auc", header: "Ranking (0.5 is chance)", cell: (r: Row) => r.auc ?? "n/a" },
                              ]} />
                              <Box variant="h4">Does a stated probability match what happened? (rule in use)</Box>
                              <Table variant="embedded" items={chosenReliability.filter((b) => b.count > 0)} columnDefinitions={[
                                { id: "range", header: "Stated probability", cell: (b: Row) => b.range },
                                { id: "count", header: "Functions", cell: (b: Row) => b.count },
                                { id: "pred", header: "Average stated", cell: (b: Row) => pct(b.predicted) },
                                { id: "obs", header: "Actually changed", cell: (b: Row) => pct(b.observed) },
                              ]} />
                            </>
                          )}
                        </SpaceBetween>
                      </Container>
                    )}

                    {run?.status === "completed" && search && (
                      <Container header={<Header variant="h2" description="Commit messages from the newer half are used as questions. A hit means a function the commit changed is in the results.">Search: how often the answer was found</Header>}>
                        {search.status !== "evaluated" ? <Alert type="info">{search.note}</Alert> : (
                          <SpaceBetween size="m">
                            <Table variant="embedded" items={[
                              { order: "Fixed order", ...search.hit_rate_fixed },
                              { order: "Calibrated order", ...search.hit_rate_calibrated },
                            ]} columnDefinitions={[
                              { id: "order", header: `Order (${search.questions} questions)`, cell: (r: Row) => r.order },
                              { id: "t1", header: "Answer is first", cell: (r: Row) => pct(r.top_1) },
                              { id: "t5", header: "In top 5", cell: (r: Row) => pct(r.top_5) },
                              { id: "t10", header: "In top 10", cell: (r: Row) => pct(r.top_10) },
                            ]} />
                            {search.match?.status === "calibrated" ? (
                              <Box>Match confidence, scored on {search.match.scored_on_questions} questions: calibration error {pct(search.match.prior.calibration_error)} with the prior, {pct(search.match.learned.calibration_error)} after fitting. {search.match.model_saved ? "The fitted version is now in use." : "The prior stays in use."}</Box>
                            ) : <Box color="text-body-secondary">{search.match?.note}</Box>}
                            {search.reordering && <Alert type={summary.guards?.rerank?.trusted === false ? "warning" : "success"}>{search.reordering}</Alert>}
                            <Box variant="small">Descriptions were written from today's code, which already contains these changes, so these hit rates flatter both orders equally.</Box>
                          </SpaceBetween>
                        )}
                      </Container>
                    )}
                  </SpaceBetween>
                ),
              },
              {
                id: "log", label: "Decision log",
                content: (
                  <Container header={<Header variant="h2" description="The latest 100 decisions, with what the fixed rule did in the same place. This log is what calibration is scored against.">Every decision is recorded</Header>}>
                    <Paged items={decisions} columns={decisionColumns} empty="No decisions logged yet." />
                  </Container>
                ),
              },
            ]}
          />
        </>
      )}
    </SpaceBetween>
  );
}
