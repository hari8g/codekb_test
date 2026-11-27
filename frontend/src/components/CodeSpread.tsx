import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import Box from "@cloudscape-design/components/box";
import Spinner from "@cloudscape-design/components/spinner";
import { api, SpaceSummary } from "../api/client";

const FOLDER_TONES = ["#007bc0", "#0f766e", "#b45309", "#6d28d9", "#be185d", "#0e7490"];
const TYPE_TONE: Record<string, string> = {
  class: "#007bc0",
  method: "#0f766e",
  function: "#6d28d9",
  variable: "#b45309",
  constant: "#be185d",
};
const TYPE_LABEL: Record<string, string> = {
  class: "Classes",
  method: "Methods",
  function: "Functions",
  variable: "Variables",
  constant: "Constants",
};

interface FileSlice {
  path: string;
  name: string;
  lines: number;
  count: number;
  types: Record<string, number>;
}

interface FolderSlice {
  name: string;
  lines: number;
  count: number;
  tone: string;
  files: FileSlice[];
}

function relativePath(spaceId: string, filePath: string): string {
  const marker = `${spaceId}/`;
  const at = filePath.lastIndexOf(marker);
  const rel = at >= 0 ? filePath.slice(at + marker.length) : filePath.split(/[/\\]/).slice(-2).join("/");
  return rel.replace(/^\/+/, "");
}

function buildFolders(spaceId: string, components: Record<string, any>[]): FolderSlice[] {
  const files = new Map<string, FileSlice>();
  for (const component of components) {
    const path = relativePath(spaceId, String(component.file_path || "unknown"));
    const start = Number(component.line_number) || 1;
    const end = Number(component.end_line_number) || start;
    const span = Math.max(1, end - start + 1);
    const type = String(component.type || "other");
    const current = files.get(path) ?? { path, name: path.split("/").pop() || path, lines: 0, count: 0, types: {} };
    current.lines += span;
    current.count += 1;
    current.types[type] = (current.types[type] || 0) + 1;
    files.set(path, current);
  }
  const folders = new Map<string, FolderSlice>();
  let tone = 0;
  for (const file of [...files.values()].sort((a, b) => b.lines - a.lines)) {
    const name = file.path.includes("/") ? file.path.split("/")[0] : "Top level";
    const folder = folders.get(name) ?? {
      name,
      lines: 0,
      count: 0,
      tone: FOLDER_TONES[tone++ % FOLDER_TONES.length],
      files: [],
    };
    folder.lines += file.lines;
    folder.count += file.count;
    folder.files.push(file);
    folders.set(name, folder);
  }
  return [...folders.values()].sort((a, b) => b.lines - a.lines);
}

function typeRows(components: Record<string, any>[]): { type: string; count: number }[] {
  const counts: Record<string, number> = {};
  for (const component of components) {
    const type = String(component.type || "other");
    counts[type] = (counts[type] || 0) + 1;
  }
  return Object.entries(counts)
    .map(([type, count]) => ({ type, count }))
    .sort((a, b) => b.count - a.count);
}

export default function CodeSpread({ spaces }: { spaces: SpaceSummary[] }) {
  const navigate = useNavigate();
  const ready = useMemo(
    () => [...spaces].filter((space) => (space.component_count ?? 0) > 0 || space.status === "READY")
      .sort((a, b) => (b.component_count ?? 0) - (a.component_count ?? 0)),
    [spaces],
  );
  const [spaceId, setSpaceId] = useState(ready[0]?.space_id ?? "");
  const [picked, setPicked] = useState<string | null>(null);

  useEffect(() => {
    if (!ready.some((space) => space.space_id === spaceId)) setSpaceId(ready[0]?.space_id ?? "");
  }, [ready, spaceId]);

  const { data: components = [], isLoading, isError } = useQuery({
    queryKey: ["spread", spaceId],
    queryFn: () => api.listComponents(spaceId),
    enabled: Boolean(spaceId),
  });

  const folders = useMemo(() => buildFolders(spaceId, components), [spaceId, components]);
  const types = useMemo(() => typeRows(components), [components]);
  const totalLines = folders.reduce((sum, folder) => sum + folder.lines, 0) || 1;
  const totalParts = types.reduce((sum, row) => sum + row.count, 0) || 1;
  const active = folders.flatMap((folder) => folder.files).find((file) => file.path === picked) ?? null;
  const space = ready.find((item) => item.space_id === spaceId);

  if (!spaceId) return null;
  if (isLoading) {
    return <Box textAlign="center" padding="l"><Spinner /></Box>;
  }
  if (isError || folders.length === 0) {
    return <Box color="text-body-secondary">The shape of this repository is not available yet.</Box>;
  }

  return (
    <div className="spread">
      {ready.length > 1 && (
        <div className="spread-repos" role="tablist" aria-label="Repository">
          {ready.map((item) => (
            <button
              key={item.space_id}
              type="button"
              role="tab"
              aria-selected={item.space_id === spaceId}
              className={item.space_id === spaceId ? "is-on" : ""}
              onClick={() => { setSpaceId(item.space_id); setPicked(null); }}
            >
              <strong>{item.space_name || item.space_id}</strong>
              <span>{(item.component_count ?? 0).toLocaleString()}</span>
            </button>
          ))}
        </div>
      )}

      <div className="spread-stage" aria-label={`Code in ${space?.space_name || spaceId}, sized by how much of it each file holds`}>
        {folders.map((folder) => (
          <section
            key={folder.name}
            className="spread-folder"
            style={{ ["--tone" as string]: folder.tone, ["--grow" as string]: String(folder.lines) }}
          >
            <header>
              <strong>{folder.name}</strong>
              <span>{Math.round((folder.lines / totalLines) * 100)}%</span>
            </header>
            <div className="spread-files">
              {folder.files.map((file) => (
                <button
                  key={file.path}
                  type="button"
                  className={`spread-file${picked === file.path ? " is-on" : ""}`}
                  style={{ ["--grow" as string]: String(file.lines) }}
                  aria-pressed={picked === file.path}
                  onClick={() => setPicked((current) => current === file.path ? null : file.path)}
                >
                  <b>{file.name}</b>
                  <em>{file.lines.toLocaleString()} lines</em>
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>

      <div className="spread-detail">
        {active ? (
          <>
            <div>
              <strong>{active.path}</strong>
              <span>{active.lines.toLocaleString()} lines · {active.count} part{active.count === 1 ? "" : "s"}</span>
            </div>
            <button type="button" onClick={() => navigate(`/spaces/${spaceId}`)}>Open repository</button>
          </>
        ) : (
          <span>Select a file. Its size is how many lines of code it holds.</span>
        )}
      </div>

      <div className="spread-mix" aria-hidden={false}>
        <div className="spread-bar">
          {types.map((row) => (
            <span
              key={row.type}
              style={{ width: `${(row.count / totalParts) * 100}%`, background: TYPE_TONE[row.type] || "#64748b" }}
              title={`${TYPE_LABEL[row.type] || row.type}: ${row.count}`}
            />
          ))}
        </div>
        <div className="spread-legend">
          {types.map((row) => (
            <span key={row.type}>
              <i style={{ background: TYPE_TONE[row.type] || "#64748b" }} />
              {TYPE_LABEL[row.type] || row.type}
              <b>{row.count}</b>
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
