import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { NexoraClient } from "./api";
import { AuthGate } from "./components/AuthGate";
import { ChatSection, type EffortLevel } from "./components/ChatSection";
import { LoadingScreen, type LoadingStep } from "./components/LoadingScreen";
import { NavRail, type NavTab } from "./components/NavRail";
import { Topbar, type ThemeMode } from "./components/Topbar";
import { invokeTauri, isTauriRuntime, type BackendMode } from "./utils/tauriBridge";
import type {
  ArchiveMessage,
  AuthMeResponse,
  AuthSessionResponse,
  CombinedLearning,
  Conversation,
  EventEnvelope,
  HealthResponse,
  MemoryItem,
  Objective,
  ObjectiveDetail,
  OperatingMode,
  PolicyRule,
  RagStatusResponse,
  SidecarStatus,
} from "./types";

const TasksSection = lazy(() =>
  import("./components/TasksSection").then((m) => ({ default: m.TasksSection })),
);
const ModelsSection = lazy(() =>
  import("./components/ModelsSection").then((m) => ({ default: m.ModelsSection })),
);
const ToolsSection = lazy(() =>
  import("./components/ToolsSection").then((m) => ({ default: m.ToolsSection })),
);
const SettingsSection = lazy(() =>
  import("./components/SettingsSection").then((m) => ({ default: m.SettingsSection })),
);

export function App() {
  const [tab, setTab] = useState<NavTab>("chat");
  const [theme, setTheme] = useState<ThemeMode>(
    () => (localStorage.getItem("nexora_theme") as ThemeMode) ?? "light",
  );
  const [baseUrl, setBaseUrl] = useState(
    () => localStorage.getItem("nexora_url") ?? "http://127.0.0.1:8420",
  );
  const [backendMode, setBackendMode] = useState<BackendMode>(
    () => (localStorage.getItem("nexora_backend_mode") as BackendMode) ?? "remote",
  );
  const [modeBusy, setModeBusy] = useState(false);
  const [token, setToken] = useState(
    () => localStorage.getItem("nexora_token") ?? "",
  );
  const client = useMemo(
    () => new NexoraClient(baseUrl.replace(/\/$/, ""), token),
    [baseUrl, token],
  );

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [objectives, setObjectives] = useState<Objective[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ObjectiveDetail | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [learning, setLearning] = useState<CombinedLearning | null>(null);
  const [rules, setRules] = useState<PolicyRule[]>([]);
  const [authMe, setAuthMe] = useState<AuthMeResponse | null>(null);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [sidecar, setSidecar] = useState<SidecarStatus | null>(null);
  const [ragStatus, setRagStatus] = useState<RagStatusResponse | null>(null);
  const [modelsDir, setModelsDir] = useState("");
  const [modelPath, setModelPath] = useState("");
  const [modelId, setModelId] = useState("qwen3-8b");
  const [error, setError] = useState<string | null>(null);

  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [chatMessages, setChatMessages] = useState<ArchiveMessage[]>([]);
  const [chatBusy, setChatBusy] = useState(false);
  const [showNewComposer, setShowNewComposer] = useState(false);
  const [processLoading, setProcessLoading] = useState<{
    title: string;
    detail: string;
    progress: number;
    steps?: LoadingStep[];
  } | null>(null);

  const lastSeqRef = useRef(0);
  const bootDoneRef = useRef(false);
  const loadingDismissedRef = useRef(false);
  const activeConvIdRef = useRef<string | null>(null);
  const chatBusyRef = useRef(false);

  useEffect(() => {
    activeConvIdRef.current = activeConvId;
  }, [activeConvId]);

  useEffect(() => {
    chatBusyRef.current = chatBusy;
  }, [chatBusy]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("nexora_theme", theme);
  }, [theme]);

  const saveConnection = useCallback(
    (url: string, nextToken: string) => {
      const cleanUrl = url.trim().replace(/\/$/, "");
      const cleanToken = nextToken.trim();
      const urlChanged = cleanUrl !== baseUrl;
      localStorage.setItem("nexora_url", cleanUrl);
      if (urlChanged && !cleanToken) {
        localStorage.removeItem("nexora_token");
        localStorage.removeItem("nexora_refresh_token");
        setAuthMe(null);
      } else {
        localStorage.setItem("nexora_token", cleanToken);
      }
      setBaseUrl(cleanUrl);
      setToken(cleanToken);
    },
    [baseUrl],
  );

  const handleSwitchBackendMode = useCallback(
    async (nextMode: BackendMode, remoteUrl?: string) => {
      setModeBusy(true);
      setError(null);
      try {
        localStorage.removeItem("nexora_token");
        localStorage.removeItem("nexora_refresh_token");
        setToken("");
        setAuthMe(null);
        setConversations([]);
        setObjectives([]);
        setMemories([]);
        setLearning(null);
        setActiveConvId(null);
        setChatMessages([]);
        setRagStatus(null);
        setSidecar(null);

        localStorage.setItem("nexora_backend_mode", nextMode);
        setBackendMode(nextMode);

        if (nextMode === "local") {
          if (isTauriRuntime()) {
            await invokeTauri("start_local_backend");
          }
          const localUrl = "http://127.0.0.1:8420";
          localStorage.setItem("nexora_url", localUrl);
          setBaseUrl(localUrl);
        } else {
          if (isTauriRuntime()) {
            await invokeTauri("stop_local_backend");
          }
          if (remoteUrl && remoteUrl.trim()) {
            const cleanUrl = remoteUrl.trim().replace(/\/$/, "");
            localStorage.setItem("nexora_url", cleanUrl);
            setBaseUrl(cleanUrl);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setModeBusy(false);
      }
    },
    [],
  );

  const handleAuthSuccess = useCallback((session: AuthSessionResponse) => {
    localStorage.setItem("nexora_token", session.access_token);
    localStorage.setItem("nexora_refresh_token", session.refresh_token);
    setToken(session.access_token);
    setNeedsSetup(false);
  }, []);

  const handleSignOut = useCallback(async () => {
    const rt = localStorage.getItem("nexora_refresh_token");
    if (rt) {
      await client.authLogout(rt).catch(() => undefined);
    }
    localStorage.removeItem("nexora_refresh_token");
    localStorage.removeItem("nexora_token");
    setToken("");
    setAuthMe(null);
    setConversations([]);
    setObjectives([]);
    setMemories([]);
    setLearning(null);
    setActiveConvId(null);
    setChatMessages([]);
  }, [client]);

  const applySidecarSnapshot = useCallback((sc: SidecarStatus) => {
    setSidecar(sc);
    setModelsDir(sc.models_dir);
    localStorage.setItem("nexora_models_dir", sc.models_dir);
    setModelPath(sc.model_path);
    setModelId(sc.model_id);
  }, []);

  const refreshAll = useCallback(async () => {
    const isInitialBoot = !bootDoneRef.current;
    const makeSteps = (
      core: LoadingStep["status"],
      workspace: LoadingStep["status"],
      memory: LoadingStep["status"],
      engine: LoadingStep["status"],
    ): LoadingStep[] => [
      { label: "Connect to NEXORA Core", status: core },
      { label: "Load Workspace & Conversations", status: workspace },
      { label: "Load Memory & Policy Brain", status: memory },
      { label: "Check Model Engine", status: engine },
    ];

    if (isInitialBoot) {
      loadingDismissedRef.current = false;
      setProcessLoading({
        title: "Starting NEXORA",
        detail: "Connecting to local intelligence core...",
        progress: 10,
        steps: makeSteps("active", "pending", "pending", "pending"),
      });
    }

    setError(null);
    try {
      let h: HealthResponse | null = null;
      const maxAttempts = isInitialBoot ? 10 : 1;
      for (let attempt = 0; attempt < maxAttempts; attempt++) {
        try {
          h = await client.health();
          break;
        } catch (err) {
          if (attempt === maxAttempts - 1) throw err;
          await new Promise((r) => setTimeout(r, 300));
        }
      }
      setHealth(h);
      const st = await client.authStatus().catch(() => ({ needs_setup: false }));
      setNeedsSetup(st.needs_setup);

      let activeToken = token;
      let meRes: AuthMeResponse | null = null;

      if (activeToken) {
        meRes = await client.authMe().catch(() => null);
      }

      if (!meRes || meRes.user.id === "default") {
        const rt = localStorage.getItem("nexora_refresh_token");
        if (rt) {
          try {
            const refreshed = await client.authRefresh(rt);
            handleAuthSuccess(refreshed);
            activeToken = refreshed.access_token;
          } catch {
            localStorage.removeItem("nexora_refresh_token");
            localStorage.removeItem("nexora_token");
            setToken("");
            setAuthMe(null);
            if (isInitialBoot) {
              bootDoneRef.current = true;
              setProcessLoading(null);
            }
            return;
          }
        } else {
          if (activeToken) {
            localStorage.removeItem("nexora_token");
            setToken("");
          }
          setAuthMe(null);
          if (isInitialBoot) {
            bootDoneRef.current = true;
            setProcessLoading(null);
          }
          return;
        }
      }

      if (meRes) {
        setAuthMe(meRes);
      }

      if (isInitialBoot && !loadingDismissedRef.current) {
        setProcessLoading({
          title: "Starting NEXORA",
          detail: "Loading tasks and conversation archive...",
          progress: 35,
          steps: makeSteps("done", "active", "pending", "pending"),
        });
      }

      const [list, convs] = await Promise.all([
        client.listObjectives(),
        client.listConversations(),
      ]);
      setObjectives(list);
      setConversations(convs);

      if (isInitialBoot && !loadingDismissedRef.current) {
        setProcessLoading({
          title: "Starting NEXORA",
          detail: "Loading personalization & behavioral rules...",
          progress: 65,
          steps: makeSteps("done", "done", "active", "pending"),
        });
      }

      const [mems, learned, polRules] = await Promise.all([
        client.listMemories(),
        client.getLearning(),
        client.listRules(),
      ]);
      setMemories(mems);
      setLearning(learned);
      setRules(polRules);

      if (isInitialBoot && !loadingDismissedRef.current) {
        setProcessLoading({
          title: "Starting NEXORA",
          detail: "Checking local llama.cpp engine...",
          progress: 85,
          steps: makeSteps("done", "done", "done", "active"),
        });
      }

      const [sc, rag] = await Promise.all([
        client.modelsStatus(),
        client.ragStatus().catch(() => null),
      ]);
      applySidecarSnapshot(sc);
      if (rag) setRagStatus(rag);

      // In local mode on initial boot, automatically start the chat model and
      // embedding model sidecars if they are available but not yet running.
      if (isInitialBoot && backendMode === "local") {
        const shouldStartChat =
          !sc.running &&
          !sc.healthy &&
          (Boolean(sc.model_path) || sc.available_models.length > 0);
        const shouldStartRag =
          Boolean(rag) &&
          !rag!.sidecar.running &&
          !rag!.sidecar.healthy &&
          Boolean(rag!.sidecar.model_path);

        if (shouldStartChat || shouldStartRag) {
          if (!loadingDismissedRef.current) {
            setProcessLoading({
              title: "Starting NEXORA",
              detail: "Starting local chat and embedding models...",
              progress: 92,
              steps: makeSteps("done", "done", "done", "active"),
            });
          }
          await Promise.all([
            shouldStartChat
              ? client
                  .startSidecar()
                  .then((nextSc) => applySidecarSnapshot(nextSc))
                  .catch(() => undefined)
              : Promise.resolve(),
            shouldStartRag
              ? client
                  .ragStart()
                  .then(() => client.ragStatus().then(setRagStatus))
                  .catch(() => undefined)
              : Promise.resolve(),
          ]);
        }
      }

      if (selectedId) {
        const d = await client.getObjectiveDetail(selectedId);
        setDetail(d);
      }

      if (isInitialBoot) {
        bootDoneRef.current = true;
        if (!loadingDismissedRef.current) {
          setProcessLoading({
            title: "Starting NEXORA",
            detail: "Everything loaded and ready.",
            progress: 100,
            steps: makeSteps("done", "done", "done", "done"),
          });
          setTimeout(() => setProcessLoading(null), 220);
        }
      }
    } catch (err) {
      setHealth(null);
      setError(err instanceof Error ? err.message : String(err));
      if (isInitialBoot) {
        bootDoneRef.current = true;
        setProcessLoading(null);
      }
    }
  }, [applySidecarSnapshot, backendMode, client, selectedId, token]);

  const trackSidecarLoad = useCallback(
    async (label: string, action: () => Promise<SidecarStatus>) => {
      loadingDismissedRef.current = false;
      setError(null);
      setProcessLoading({
        title: label,
        detail: "Initializing llama-server sidecar...",
        progress: 18,
        steps: [
          { label: "Apply model configuration", status: "active" },
          { label: "Start llama-server process", status: "pending" },
          { label: "Load GGUF weights into memory", status: "pending" },
        ],
      });

      try {
        const initial = await action();
        applySidecarSnapshot(initial);
        if (initial.healthy || !initial.running) {
          setProcessLoading({
            title: label,
            detail: initial.healthy ? "Model loaded and healthy." : "Sidecar stopped.",
            progress: 100,
            steps: [
              { label: "Apply model configuration", status: "done" },
              { label: "Start llama-server process", status: "done" },
              { label: "Load GGUF weights into memory", status: "done" },
            ],
          });
          setTimeout(() => setProcessLoading(null), 260);
          return;
        }

        for (let tick = 0; tick < 120; tick++) {
          if (loadingDismissedRef.current) return;
          const pct = Math.min(95, 35 + tick * 2);
          setProcessLoading({
            title: label,
            detail: `Loading ${initial.model_id || "model"} weights into ${initial.nvidia_gpu_detected && initial.compute_backend !== "cpu" ? "VRAM/RAM" : "RAM"}...`,
            progress: pct,
            steps: [
              { label: "Apply model configuration", status: "done" },
              { label: "Start llama-server process", status: "done" },
              { label: "Load GGUF weights into memory", status: "active" },
            ],
          });
          await new Promise((r) => setTimeout(r, 500));
          const latest = await client.modelsStatus();
          applySidecarSnapshot(latest);
          if (latest.healthy || !latest.running) {
            if (!loadingDismissedRef.current) {
              setProcessLoading({
                title: label,
                detail: latest.healthy ? "Model ready for inference." : "Sidecar stopped.",
                progress: 100,
                steps: [
                  { label: "Apply model configuration", status: "done" },
                  { label: "Start llama-server process", status: "done" },
                  { label: "Load GGUF weights into memory", status: "done" },
                ],
              });
              setTimeout(() => setProcessLoading(null), 260);
            }
            return;
          }
        }
        setProcessLoading(null);
      } catch (err) {
        setProcessLoading(null);
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [applySidecarSnapshot, client],
  );

  useEffect(() => {
    let cancelled = false;
    const boot = async () => {
      if (isTauriRuntime() && backendMode === "local") {
        await invokeTauri("start_local_backend").catch(() => undefined);
      }
      if (!cancelled) {
        void refreshAll();
      }
    };
    void boot();
    return () => {
      cancelled = true;
    };
  }, [backendMode, refreshAll]);

  useEffect(() => {
    if (!token) return;
    const chatStarting = Boolean(sidecar && sidecar.running && !sidecar.healthy);
    const ragStarting = Boolean(
      ragStatus && ragStatus.sidecar.model_path && !ragStatus.sidecar.healthy,
    );
    if (!chatStarting && !ragStarting) return;

    const timer = setInterval(() => {
      if (chatStarting) {
        void client
          .modelsStatus()
          .then(applySidecarSnapshot)
          .catch(() => undefined);
      }
      if (ragStarting) {
        void client
          .ragStatus()
          .then(setRagStatus)
          .catch(() => undefined);
      }
    }, 1500);

    return () => clearInterval(timer);
  }, [applySidecarSnapshot, client, ragStatus, sidecar, token]);

  useEffect(() => {
    if (!selectedId || !token) {
      setDetail(null);
      return;
    }
    void client
      .getObjectiveDetail(selectedId)
      .then(setDetail)
      .catch((e) => setError(String(e)));
  }, [client, selectedId, token]);

  useEffect(() => {
    if (!token) return;
    let closed = false;
    let ws: WebSocket | null = null;

    const connect = () => {
      if (closed) return;
      ws = new WebSocket(client.wsUrl(lastSeqRef.current));
      ws.onopen = () => {
        if (closed) {
          ws?.close();
          return;
        }
        setWsConnected(true);
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) setTimeout(connect, 2000);
      };
      ws.onmessage = (msg) => {
        try {
          const data = JSON.parse(msg.data) as EventEnvelope | { type?: string; kind?: string };
          if ("type" in data && data.type === "user_sync") {
            void refreshAll();
            const openConvId = activeConvIdRef.current;
            if (openConvId && !chatBusyRef.current) {
              void client
                .listMessages(openConvId)
                .then(setChatMessages)
                .catch(() => undefined);
            }
            return;
          }
          const ev = data as EventEnvelope;
          if (typeof ev.sequence !== "number" || ev.sequence <= lastSeqRef.current) return;
          lastSeqRef.current = ev.sequence;
          void refreshAll();
        } catch {
          // ignore malformed frames
        }
      };
    };

    const onFocusSync = () => {
      if (document.visibilityState === "visible") {
        void refreshAll();
        const openConvId = activeConvIdRef.current;
        if (openConvId && !chatBusyRef.current) {
          void client
            .listMessages(openConvId)
            .then(setChatMessages)
            .catch(() => undefined);
        }
      }
    };
    window.addEventListener("focus", onFocusSync);
    document.addEventListener("visibilitychange", onFocusSync);

    connect();
    return () => {
      closed = true;
      window.removeEventListener("focus", onFocusSync);
      document.removeEventListener("visibilitychange", onFocusSync);
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.close();
      }
    };
  }, [client, token, refreshAll]);

  const handleSendChat = useCallback(
    async (text: string, effort: EffortLevel = "medium") => {
      const clean = text.trim();
      if (!clean || chatBusy) return;
      if (!token) {
        setError("Set your Backend API Token in Settings to chat.");
        setTab("settings");
        return;
      }
      setError(null);
      chatBusyRef.current = true;
      setChatBusy(true);
      const tempUserId = `temp-user-${Date.now()}`;
      const tempBotId = `temp-bot-${Date.now()}`;
      const optimisticUser: ArchiveMessage = {
        id: tempUserId,
        conversation_id: activeConvId ?? "pending",
        seq_order: chatMessages.length + 1,
        role: "user",
        content: clean,
        model_id: null,
        created_at: new Date().toISOString(),
      };
      const streamingBot: ArchiveMessage = {
        id: tempBotId,
        conversation_id: activeConvId ?? "pending",
        seq_order: chatMessages.length + 2,
        role: "assistant",
        content: "<think>",
        model_id: modelId || null,
        created_at: new Date().toISOString(),
      };
      setChatMessages((prev) => [...prev, optimisticUser, streamingBot]);

      let accumulated = "";
      try {
        await client.streamChat(
          clean,
          activeConvId,
          (delta) => {
            accumulated += delta;
            setChatMessages((prev) =>
              prev.map((m) => (m.id === tempBotId ? { ...m, content: accumulated } : m)),
            );
          },
          (res) => {
            activeConvIdRef.current = res.conversation_id;
            setActiveConvId(res.conversation_id);
            setChatMessages((prev) => [
              ...prev.filter((m) => m.id !== tempUserId && m.id !== tempBotId),
              res.user_message,
              res.assistant_message,
            ]);
            void refreshAll();
          },
          effort,
        );
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (accumulated.trim().length > 0) {
          setChatMessages((prev) =>
            prev.map((m) =>
              m.id === tempBotId ? { ...m, content: `${accumulated}\n\n[Stream interrupted: ${msg}]` } : m,
            ),
          );
        } else {
          setChatMessages((prev) => prev.filter((m) => m.id !== tempBotId));
        }
        setError(msg);
      } finally {
        chatBusyRef.current = false;
        setChatBusy(false);
      }
    },
    [activeConvId, chatBusy, chatMessages.length, client, modelId, refreshAll, token],
  );

  const createAndOpenTask = useCallback(
    async (
      title: string,
      description: string,
      mode: OperatingMode = "supervised",
    ) => {
      if (!token) {
        setError("Set your Backend API Token in Settings to create tasks.");
        setTab("settings");
        return;
      }
      try {
        const created = await client.createObjective({
          title: title.trim(),
          description: description.trim(),
          operating_mode: mode,
          workspace_scope: ".",
        });
        const conv = await client.createConversation(created.title);
        await client.appendMessage(
          conv.id,
          "user",
          description.trim() || title.trim(),
          created.id,
        );
        await client.proposePlan(created.id, "Initial structured plan", [
          {
            client_ref: "inspect",
            goal: `Inspect workspace for: ${created.title}`,
            description: "List workspace files and verify prerequisites",
            depends_on_refs: [],
          },
          {
            client_ref: "execute",
            goal: `Complete: ${created.title}`,
            description: created.description || "Execute and verify evidence",
            depends_on_refs: ["inspect"],
          },
        ]);
        if (mode === "autopilot") {
          await client.runObjective(created.id);
        }
        setShowNewComposer(false);
        setSelectedId(created.id);
        setTab("tasks");
        await refreshAll();
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [client, refreshAll, token],
  );

  const handleProposeDemoPlan = useCallback(async () => {
    if (!detail) return;
    await client.proposePlan(detail.objective.id, "Initial structured plan", [
      {
        client_ref: "inspect",
        goal: "Inspect workspace state",
        description: "List workspace files and verify prerequisites",
        depends_on_refs: [],
      },
      {
        client_ref: "execute",
        goal: "Synthesize findings",
        description: "Verify evidence and report completion",
        depends_on_refs: ["inspect"],
      },
    ]);
    await refreshAll();
  }, [client, detail, refreshAll]);

  const handleSwitchModel = useCallback(
    async (nextPath: string, nextId: string) => {
      if (!token || !nextPath) return;
      setModelPath(nextPath);
      setModelId(nextId);
      await trackSidecarLoad(`Loading ${nextId}`, () =>
        client
          .updateModelsConfig({
            compute_backend: "auto",
            models_dir: modelsDir,
            model_path: nextPath,
            model_id: nextId,
            restart: true,
          })
          .then((sc) => {
            applySidecarSnapshot(sc);
            return sc;
          }),
      );
    },
    [applySidecarSnapshot, client, modelsDir, token, trackSidecarLoad],
  );

  const handleStartEmbeddings = useCallback(async () => {
    if (!token) return;
    setError(null);
    try {
      await client.ragStart();
      const rag = await client.ragStatus();
      setRagStatus(rag);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [client, token]);

  const handleRefreshRag = useCallback(async () => {
    if (!token) return;
    try {
      const rag = await client.ragStatus();
      setRagStatus(rag);
    } catch {
      // ignore transient poll failures
    }
  }, [client, token]);

  const isOnline = health?.status === "ok";
  const isAuthenticated = Boolean(token && authMe && authMe.user.id !== "default");

  if (!isAuthenticated) {
    return (
      <>
        <AuthGate
          client={client}
          baseUrl={baseUrl}
          backendMode={backendMode}
          modeBusy={modeBusy}
          needsSetup={needsSetup}
          theme={theme}
          initialError={error}
          onSwitchBackendMode={handleSwitchBackendMode}
          onSaveBaseUrl={(url) => saveConnection(url, "")}
          onToggleTheme={() => setTheme(theme === "dark" ? "light" : "dark")}
          onAuthSuccess={handleAuthSuccess}
        />
        {processLoading && (
          <LoadingScreen
            title={processLoading.title}
            detail={processLoading.detail}
            progress={processLoading.progress}
            steps={processLoading.steps}
            onDismiss={() => {
              loadingDismissedRef.current = true;
              setProcessLoading(null);
            }}
          />
        )}
      </>
    );
  }

  return (
    <div className="app-shell">
      <Topbar
        isOnline={isOnline}
        theme={theme}
        user={authMe?.user ?? null}
        onNewAction={() => {
          if (tab === "chat") {
            setActiveConvId(null);
            setChatMessages([]);
          } else {
            setTab("tasks");
            setSelectedId(null);
            setShowNewComposer(true);
          }
        }}
        onRefresh={() => void refreshAll()}
        onToggleTheme={() => setTheme(theme === "dark" ? "light" : "dark")}
        onOpenAccount={() => setTab("settings")}
      />

      <div className="body-layout">
        <NavRail tab={tab} onSelectTab={setTab} />

        <main className="content-area">
          <div style={{ display: tab === "chat" ? "contents" : "none" }}>
            <ChatSection
              client={client}
              conversations={conversations}
              activeConvId={activeConvId}
              chatMessages={chatMessages}
              chatBusy={chatBusy}
              sidecar={sidecar}
              ragStatus={ragStatus}
              modelPath={modelPath}
              error={error}
              onSelectConversation={setActiveConvId}
              onSetChatMessages={setChatMessages}
              onSendChat={handleSendChat}
              onSwitchModel={handleSwitchModel}
              onStartEmbeddings={handleStartEmbeddings}
              onOpenModels={() => setTab("models")}
              onCreateTask={(title, desc) => createAndOpenTask(title, desc)}
              onRefresh={refreshAll}
              onError={setError}
            />
          </div>

          <Suspense
            fallback={
              <div className="page-pad" style={{ justifyContent: "center", alignItems: "center" }}>
                <div className="loading-card">
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <strong>Loading module...</strong>
                    <span className="tag tag-yellow">75%</span>
                  </div>
                  <div className="loading-bar-track">
                    <div className="loading-bar-fill" style={{ width: "75%" }} />
                  </div>
                </div>
              </div>
            }
          >
            {tab === "tasks" && (
              <TasksSection
                client={client}
                objectives={objectives}
                selectedId={selectedId}
                detail={detail}
                showNewComposer={showNewComposer}
                error={error}
                onSelectObjective={setSelectedId}
                onSetShowNewComposer={setShowNewComposer}
                onCreateTask={createAndOpenTask}
                onProposeDemoPlan={handleProposeDemoPlan}
                onRefresh={refreshAll}
              />
            )}

            {tab === "models" && (
              <ModelsSection
                client={client}
                token={token}
                sidecar={sidecar}
                ragStatus={ragStatus}
                modelsDir={modelsDir}
                modelPath={modelPath}
                error={error}
                onSetSidecar={setSidecar}
                onSetModelsDir={setModelsDir}
                onSetModelPath={setModelPath}
                onSetModelId={setModelId}
                onRefreshRag={handleRefreshRag}
                onStartEmbeddings={handleStartEmbeddings}
                onError={setError}
                onTrackSidecarLoad={trackSidecarLoad}
              />
            )}

            {(tab === "tools" || tab === "skills" || tab === "mcp") && (
              <ToolsSection
                mode={tab}
                client={client}
                token={token}
                ragStatus={ragStatus}
                onSetRagStatus={setRagStatus}
                onOpenModels={() => setTab("models")}
              />
            )}

            {tab === "settings" && (
              <SettingsSection
                client={client}
                baseUrl={baseUrl}
                backendMode={backendMode}
                modeBusy={modeBusy}
                token={token}
                wsConnected={wsConnected}
                theme={theme}
                memories={memories}
                learning={learning}
                rules={rules}
                authMe={authMe}
                needsSetup={needsSetup}
                error={error}
                onSwitchBackendMode={handleSwitchBackendMode}
                onSaveConnection={saveConnection}
                onAuthSuccess={handleAuthSuccess}
                onSignOut={handleSignOut}
                onSetTheme={setTheme}
                onRefresh={refreshAll}
              />
            )}
          </Suspense>
        </main>
      </div>

      {processLoading && (
        <LoadingScreen
          title={processLoading.title}
          detail={processLoading.detail}
          progress={processLoading.progress}
          steps={processLoading.steps}
          onDismiss={() => {
            loadingDismissedRef.current = true;
            setProcessLoading(null);
          }}
        />
      )}
    </div>
  );
}
