import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Spinner from "@cloudscape-design/components/spinner";
import { api, SpaceSummary } from "../api/client";
import CodeJourney from "../components/CodeJourney";
import LanguagePills from "../components/LanguagePills";

function MetricCard({ title, value, description }: { title: string; value: string | number; description?: React.ReactNode }) {
  return (
    <div>
      <Box variant="awsui-key-label">{title}</Box>
      <Box variant="awsui-value-large">{typeof value === "number" ? value.toLocaleString() : value}</Box>
      {description && <Box display="block" variant="small" color="text-body-secondary">{description}</Box>}
    </div>
  );
}

function statusWord(status?: string): string {
  if (status === "READY") return "Ready";
  if (status === "FAILED" || status === "REFRESH_FAILED") return "Failed";
  if (!status) return "";
  return "Working";
}

export default function Overview() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: metrics, isLoading: metricsLoading, error: metricsError } = useQuery({
    queryKey: ["globalMetrics"],
    queryFn: () => api.getGlobalMetrics(),
  });
  const { data: spaces = [], isLoading: spacesLoading } = useQuery({
    queryKey: ["spaces"],
    queryFn: () => api.listSpaces(),
  });
  const { data: hyperspaces = [], isLoading: hsLoading } = useQuery({
    queryKey: ["hyperspaces"],
    queryFn: () => api.listHyperspaces(),
  });

  const loading = metricsLoading || spacesLoading || hsLoading;
  const error = metricsError ? (metricsError as Error).message : null;

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["globalMetrics"] });
    queryClient.invalidateQueries({ queryKey: ["spaces"] });
    queryClient.invalidateQueries({ queryKey: ["hyperspaces"] });
  };

  if (loading) {
    return (
      <Box textAlign="center" padding="xxl">
        <Spinner size="large" />
      </Box>
    );
  }

  if (error) {
    return <StatusIndicator type="error">Could not load the home page: {error}</StatusIndicator>;
  }

  const m = metrics!;
  const shownSpaces = [...spaces].sort((a, b) => (b.component_count ?? 0) - (a.component_count ?? 0)).slice(0, 6);

  return (
    <SpaceBetween size="l">
      <Header
        variant="h1"
        description="Add a repository, ask a question about it, or describe a change for Claude Code to make."
        actions={
          <SpaceBetween direction="horizontal" size="xs">
            <Button iconName="refresh" onClick={refresh} />
            <Button variant="primary" onClick={() => navigate("/create")}>Add a repository</Button>
          </SpaceBetween>
        }
      >
        Home
      </Header>

      <div className="riaf-actions">
        {([
          ["/create", "01", "Add a repository", "Give a Git address or a zip. RIAF reads the code and gets it ready to search.", "#007bc0"],
          ["/agent", "02", "Dev agent", "Ask a question in ordinary words. Dev agent calls the API and answers from the repositories you pick.", "#6d28d9"],
          ["/build", "03", "Build a change", "Describe what should change. RIAF writes the prompt, and Claude Code can apply it.", "#0f766e"],
          ["/hyperspaces", "04", "Group repositories", "A group is repositories that belong to one system. Search and chat can then cover all of them.", "#b45309"],
        ] as const).map(([href, index, title, text, mark]) => (
          <button key={href} type="button" className="riaf-action" style={{ ["--mark" as string]: mark }} onClick={() => navigate(href)}>
            <span className="riaf-mark" aria-hidden="true">{index}</span>
            <strong>{title}</strong>
            <span>{text}</span>
            <span className="riaf-go">Open</span>
          </button>
        ))}
      </div>

      <Container
        header={
          <Header variant="h2" counter={`(${spaces.length})`} actions={<Button onClick={() => navigate("/spaces")}>See all</Button>}>
            Repositories
          </Header>
        }
      >
        {spaces.length === 0 ? (
          <Box color="text-body-secondary">None yet. Add a repository to start.</Box>
        ) : (
          <div className="riaf-rows">
            {shownSpaces.map((space: SpaceSummary) => (
              <button key={space.space_id} type="button" className="riaf-row" onClick={() => navigate(`/spaces/${space.space_id}`)}>
                <span>
                  <strong>{space.space_name || space.space_id}</strong>
                  <br />
                  <small>{[space.languages?.join(", "), space.component_count ? `${space.component_count} parts` : ""].filter(Boolean).join(" · ") || "Indexed code"}</small>
                </span>
                <small className={`riaf-pill is-${space.status === "READY" ? "ready" : space.status === "FAILED" || space.status === "REFRESH_FAILED" ? "failed" : "working"}`}>{statusWord(space.status)}</small>
              </button>
            ))}
          </div>
        )}
      </Container>

      <Container
        header={
          <Header
            variant="h2"
            counter={`(${hyperspaces.length})`}
            description="A group is only a name for repositories that belong together, such as a checkout service and the shop it talks to. It is not a separate copy of the code."
            actions={<Button onClick={() => navigate(hyperspaces.length ? "/hyperspaces" : "/hyperspaces/new")}>{hyperspaces.length ? "See groups" : "Create a group"}</Button>}
          >
            Groups
          </Header>
        }
      >
        {hyperspaces.length === 0 ? (
          <Box color="text-body-secondary">No groups yet. Create one when a question or a change spans more than one repository.</Box>
        ) : (
          <div className="riaf-rows">
            {hyperspaces.slice(0, 5).map((group) => (
              <button key={group.hyperspace_id} type="button" className="riaf-row" onClick={() => navigate(`/hyperspaces/${group.hyperspace_id}`)}>
                <span>
                  <strong>{group.name}</strong>
                  <br />
                  <small>{group.space_ids.length} repositor{group.space_ids.length === 1 ? "y" : "ies"}</small>
                </span>
              </button>
            ))}
          </div>
        )}
      </Container>

      {m.total_spaces > 0 && (
        <Container header={<Header variant="h2" description="The path follows the repository you added. Pause it, or switch to another path in that code.">How this code moves</Header>}>
          <SpaceBetween size="m">
            <CodeJourney spaces={spaces} />
            <ColumnLayout columns={4} variant="text-grid">
              <MetricCard title="Repositories" value={m.total_spaces} />
              <MetricCard title="Parts of the code" value={m.total_components} description="Functions, classes, and methods" />
              <MetricCard title="Lines of code" value={m.total_lines_of_code} />
              <MetricCard title="Languages" value={m.language_count} description={m.languages.length > 0 ? <LanguagePills languages={m.languages} marginTop={4} /> : "None yet"} />
            </ColumnLayout>
          </SpaceBetween>
        </Container>
      )}
    </SpaceBetween>
  );
}
