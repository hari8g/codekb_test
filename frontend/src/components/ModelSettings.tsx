import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import { api, ModelSettingsStatus } from "../api/client";

const PROVIDERS = [
  { value: "anthropic", label: "Anthropic API", description: "Claude models, with your Anthropic API key" },
  { value: "openai", label: "OpenAI-compatible gateway", description: "For example a LiteLLM proxy" },
  { value: "demo", label: "Demo (no AI model)", description: "Placeholder text, no network" },
];
const EMBEDDINGS = [
  { value: "lexical", label: "Built-in word matching", description: "No network; matches shared words, not meaning" },
  { value: "openai", label: "Gateway embeddings model", description: "Matches on meaning; needs an embeddings model" },
];

interface Props {
  onChanged?: () => void;
}

/** Choose the AI model and store its API key, without editing .env. */
export default function ModelSettings({ onChanged }: Props) {
  const [status, setStatus] = useState<ModelSettingsStatus | null>(null);
  const [provider, setProvider] = useState("anthropic");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [embedding, setEmbedding] = useState("lexical");
  const [embeddingModel, setEmbeddingModel] = useState("");
  const [embeddingBaseUrl, setEmbeddingBaseUrl] = useState("");
  const [embeddingKey, setEmbeddingKey] = useState("");
  const [busy, setBusy] = useState<"" | "save" | "test" | "clear">("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const fill = (s: ModelSettingsStatus) => {
    setStatus(s);
    setProvider(s.provider);
    setModel(s.provider === "demo" ? "" : s.model);
    setBaseUrl(s.base_url);
    setEmbedding(s.embedding_provider);
    setEmbeddingModel(s.embedding_model);
    setEmbeddingBaseUrl(s.embedding_base_url);
    setApiKey("");
    setEmbeddingKey("");
  };

  useEffect(() => {
    api.getModelSettings().then(fill).catch((e) => setError(String(e.message ?? e)));
  }, []);

  const run = async (kind: "save" | "test" | "clear", work: () => Promise<void>) => {
    setBusy(kind);
    setError(null);
    setNotice(null);
    try {
      await work();
    } catch (e: any) {
      setError(String(e.message ?? e));
    } finally {
      setBusy("");
    }
  };

  const save = () =>
    run("save", async () => {
      const saved = await api.saveModelSettings({
        provider,
        model: model.trim(),
        base_url: baseUrl.trim(),
        // An empty box keeps the stored key; only a typed value replaces it.
        api_key: apiKey.trim() ? apiKey.trim() : null,
        embedding_provider: embedding,
        embedding_model: embeddingModel.trim(),
        embedding_base_url: embeddingBaseUrl.trim(),
        embedding_api_key: embeddingKey.trim() ? embeddingKey.trim() : null,
      });
      const embeddingsChanged =
        status !== null &&
        (saved.embedding_provider !== status.embedding_provider || saved.embedding_model !== status.embedding_model);
      fill(saved);
      setNotice({
        ok: true,
        text: embeddingsChanged
          ? "Saved and in use. Embeddings changed: delete and re-create your spaces, because vectors from different models cannot be compared."
          : "Saved and in use. New analyses and chats use this model; no restart is needed.",
      });
      onChanged?.();
    });

  const test = () =>
    run("test", async () => {
      const result = await api.testModelSettings();
      setNotice({ ok: result.ok, text: result.message });
    });

  const clear = () =>
    run("clear", async () => {
      fill(await api.clearModelSettings());
      setNotice({ ok: true, text: "Saved settings removed. The app is back on the values from the .env file." });
      onChanged?.();
    });

  const keyPlaceholder = (set: boolean, hint: string) =>
    set ? (hint ? `Stored, ends in ${hint}. Leave empty to keep it` : "A key is set. Leave empty to keep it") : "Paste the key";
  const dirtyKey = apiKey.trim().length > 0;

  return (
    <Container
      header={
        <Header
          variant="h2"
          description="Choose the model that writes descriptions and answers chat, and store its API key. Keys are encrypted on this machine and are never shown again."
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              {status?.saved && (
                <Button onClick={clear} loading={busy === "clear"} disabled={busy !== "" && busy !== "clear"}>
                  Remove saved settings
                </Button>
              )}
              <Button onClick={test} loading={busy === "test"} disabled={(busy !== "" && busy !== "test") || dirtyKey}>
                Test connection
              </Button>
              <Button variant="primary" onClick={save} loading={busy === "save"} disabled={busy !== "" && busy !== "save"}>
                Save
              </Button>
            </SpaceBetween>
          }
        >
          AI model and API key
        </Header>
      }
    >
      <SpaceBetween size="m">
        {error && <Alert type="error" dismissible onDismiss={() => setError(null)}>{error}</Alert>}
        {notice && <Alert type={notice.ok ? "success" : "error"} dismissible onDismiss={() => setNotice(null)}>{notice.text}</Alert>}
        {dirtyKey && <Box variant="small">Save first, then test: the test uses the saved key.</Box>}

        <ColumnLayout columns={2}>
          <FormField label="Provider">
            <Select
              selectedOption={PROVIDERS.find((p) => p.value === provider) ?? null}
              options={PROVIDERS}
              onChange={({ detail }) => {
                const next = detail.selectedOption.value ?? "demo";
                setProvider(next);
                if (next === "anthropic" && !model) setModel(status?.default_models?.anthropic ?? "");
                if (next === "openai" && embedding === "lexical") setEmbedding("openai");
                if (next !== "openai" && embedding === "openai" && !embeddingBaseUrl) setEmbedding("lexical");
              }}
            />
          </FormField>
          <FormField label="In use now">
            <StatusIndicator type={status?.provider === "demo" ? "info" : status?.api_key_set || status?.provider === "openai" ? "success" : "warning"}>
              {status ? `${PROVIDERS.find((p) => p.value === status.provider)?.label ?? status.provider}${status.model && status.provider !== "demo" ? `, ${status.model}` : ""} (${status.source})` : "Loading"}
            </StatusIndicator>
          </FormField>
        </ColumnLayout>

        {provider !== "demo" && (
          <ColumnLayout columns={2}>
            <FormField
              label={provider === "anthropic" ? "Anthropic API key" : "Gateway API key"}
              description={provider === "anthropic" ? "From console.anthropic.com. Starts with sk-ant-." : "Leave empty if your gateway needs none."}
            >
              <Input
                type="password"
                value={apiKey}
                onChange={({ detail }) => setApiKey(detail.value)}
                placeholder={keyPlaceholder(!!status?.api_key_set, status?.api_key_hint ?? "")}
                autoComplete={false}
                spellcheck={false}
              />
            </FormField>
            <FormField
              label="Model"
              description={provider === "anthropic" ? "The Anthropic model name." : "The model name as your gateway knows it."}
            >
              <Input value={model} onChange={({ detail }) => setModel(detail.value)} placeholder={provider === "anthropic" ? status?.default_models?.anthropic ?? "" : "model name"} spellcheck={false} />
            </FormField>
            <FormField
              label={provider === "anthropic" ? "Endpoint address (optional)" : "Gateway address"}
              description={provider === "anthropic" ? "Only if you reach Anthropic through a proxy." : "For example http://localhost:4000/v1"}
            >
              <Input value={baseUrl} onChange={({ detail }) => setBaseUrl(detail.value)} placeholder={provider === "anthropic" ? "https://api.anthropic.com" : "http://localhost:4000/v1"} spellcheck={false} />
            </FormField>
          </ColumnLayout>
        )}

        <ColumnLayout columns={2}>
          <FormField label="Search embeddings" description="What lets search match on meaning. The Anthropic API has no embeddings model.">
            <Select
              selectedOption={EMBEDDINGS.find((e) => e.value === embedding) ?? null}
              options={EMBEDDINGS}
              onChange={({ detail }) => setEmbedding(detail.selectedOption.value ?? "lexical")}
            />
          </FormField>
          {embedding === "openai" && (
            <FormField label="Embeddings model" description="The embeddings model name on the gateway.">
              <Input value={embeddingModel} onChange={({ detail }) => setEmbeddingModel(detail.value)} placeholder="embeddings model name" spellcheck={false} />
            </FormField>
          )}
          {embedding === "openai" && (
            <FormField label="Embeddings address" description={provider === "openai" ? "Leave empty to use the gateway address above." : "The gateway that serves the embeddings model."}>
              <Input value={embeddingBaseUrl} onChange={({ detail }) => setEmbeddingBaseUrl(detail.value)} placeholder="http://localhost:4000/v1" spellcheck={false} />
            </FormField>
          )}
          {embedding === "openai" && (
            <FormField label="Embeddings API key" description={provider === "openai" ? "Leave empty to use the gateway key above." : "Leave empty if the gateway needs none."}>
              <Input
                type="password"
                value={embeddingKey}
                onChange={({ detail }) => setEmbeddingKey(detail.value)}
                placeholder={keyPlaceholder(!!status?.embedding_api_key_set, status?.embedding_api_key_hint ?? "")}
                autoComplete={false}
                spellcheck={false}
              />
            </FormField>
          )}
        </ColumnLayout>
      </SpaceBetween>
    </Container>
  );
}
