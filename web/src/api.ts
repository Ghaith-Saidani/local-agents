// Typed client for the Vision Core API (server/app.py).

export type Kind = "profile" | "episode" | "lesson" | "skill";
export const KINDS: Kind[] = ["profile", "episode", "lesson", "skill"];

/** Phase 17: who may answer in a conversation (decided in code for "auto"). */
export type ModelMode = "auto" | "local" | "cloud";

export interface Conversation {
  id: string;
  title: string;
  allow_cloud: boolean;
  model_mode: ModelMode;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  meta: {
    models?: string[];
    memories_used?: string[];
    screen?: { text: string; title?: string; app?: string } | boolean;
    choices?: string[]; // answer buttons (new-project interview, Phase 18)
    building?: boolean; // a new project is being built: the chat shows its progress
  };
  created_at: string;
  rating: number | null;
  correction: string | null;
}

export interface Memory {
  id: string;
  kind: Kind;
  content: string;
  source: string | null;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  distance?: number;
}

export interface Approval {
  id: string;
  conversation_id: string | null;
  agent: string;
  tool: string;
  args: Record<string, unknown>;
  tier: number;
  status: "pending" | "approved" | "denied" | "expired";
  created_at: string;
  decided_at: string | null;
}

export interface ProviderStatus {
  name: string;
  local: boolean;
  available: boolean;
  cooldown_seconds: number;
  paused_why: string;
}

/** Phase 17: the cloud models in the order Vision would try them now. */
export interface RankRow {
  model: string;
  score: string | null; // weekly eval, e.g. "35/37"
  left: number | null; // free requests left today
}

export interface Health {
  ollama: boolean;
  local_models: string[];
  providers: ProviderStatus[];
  user: string;
}

export interface UsageRow {
  provider: string;
  model: string;
  calls: number;
  ok_calls: number;
  today: number;
  tokens_in: number;
  tokens_out: number;
  avg_seconds: number | null;
  last_used: string;
}

export interface Source {
  n: number;
  title: string;
  url: string;
  date: string;
}

export interface ResearchItem {
  id: string;
  kind: "quick" | "deep" | "digest" | "briefing" | "recap";
  question: string;
  title: string;
  answer?: string; // only when fetched by id
  sources: Source[];
  watch_id: string | null;
  seconds: number;
  read: boolean;
  created_at: string;
  snippet?: string; // search results
}

// ---------- weekly recap (core/recap.py) ----------
export interface RecapSuggestion {
  key: string;
  kind: "eval" | "skill" | "lesson";
  text: string;
  data: { request?: string; memory_id?: string; failed?: string[] };
  status: string; // new | kept | deleted | done | dismissed
}

export interface RecapData {
  since: string;
  until: string;
  language: string;
  chart: string; // SVG built in code from the saved eval scores
  push: string;
  suggestions: RecapSuggestion[];
}

export interface Watch {
  id: string;
  topic: string;
  interval_hours: number;
  enabled: boolean;
  last_run: string | null;
  created_at: string;
}

export interface Job {
  id: string;
  kind: "briefing" | "reminder" | "prompt";
  title: string;
  payload: string;
  enabled: boolean;
  when: string;
  next_run: string | null;
  last_run: string | null;
}

export interface Notice {
  id: string;
  title: string;
  body: string;
  link: string;
  read: boolean;
  created_at: string;
}

export interface Today {
  briefing: ResearchItem | null;
  notifications: Notice[];
  unread: number;
  jobs: Job[];
  paused: boolean;
}

export interface HealthResult { name: string; ok: boolean; detail: string; seconds: number }

export interface Backup { date: string; path: string; size_mb: number; created_at: string }

export interface Reliability {
  watchdog: boolean;
  health: { results: HealthResult[]; failed: number; created_at: string } | null;
  backup_dir: string;
  disk: { same_disk: boolean | null; detail: string };
  backups: Backup[];
  week: {
    starts: number;
    restarts_after_crash: number;
    health_failures: { name: string; count: number; last_detail: string; last_at: string }[];
    alerts_sent: number;
    backup_errors: { error: string }[];
    last_backup: Backup | null;
  };
}

export interface PcHealth {
  cpu_percent: number;
  memory: { used_gb: number; total_gb: number; percent: number };
  disks: { drive: string; free_gb: number; total_gb: number; used_percent: number }[];
  gpu: { name: string; temperature_c: number; load_percent: number; memory_used_gb: number; memory_total_gb: number } | null;
  battery: { percent: number; plugged_in: boolean } | null;
  uptime_hours: number;
  top_memory: { name: string; memory_gb: number }[];
  warnings: string[];
}

export type CodeStatus = "running" | "ready" | "failed" | "untested" | "pushed" | "pr" | "discarded" | "merged";

export interface CodeTask {
  id: string;
  project: string;
  task: string;
  branch: string;
  path: string;
  status: CodeStatus;
  summary: string | null;
  attempts: number;
  tests: string | null;
  where_run: string | null;
  diff_stat: string | null;
  commit_sha: string | null;
  pr_url: string | null;
  created_at: string;
  updated_at: string;
  diff?: string;
  local?: boolean; // no remote (a project Vision built): Merge into main instead of Push
}

export interface BuildStatus {
  building: boolean;
  name?: string;
  started?: number; // seconds since 1970 (the PC's clock)
  steps?: { at: number; step: string }[];
}

export interface Project {
  name: string;
  path: string;
  tests: string;
  base: string;
}

// ---------- PR reviews (core/reviewer.py) ----------
export type ReviewStatus = "running" | "draft" | "posting" | "posted" | "failed" | "discarded";
export type RemarkKind = "bug" | "risk" | "unclear" | "style";

export interface ReviewCheck {
  name: string;
  ok: boolean;
  detail: string;
}

export interface ReviewComment {
  id: string;
  path: string;
  line: number;
  kind: RemarkKind;
  comment: string;
}

export interface Review {
  id: string;
  repo: string;
  number: number;
  title: string | null;
  author: string | null;
  outside: boolean;
  url: string | null;
  status: ReviewStatus;
  checks: ReviewCheck[];
  summary: string;
  comments: ReviewComment[];
  not_reviewed: string[];
  models: string;
  local: boolean;
  posted_url: string | null;
  error: string | null;
  created_at: string;
}

export type ReviewEvent =
  | { type: "review_started"; id: string; repo: string; number: number }
  | { type: "review_step"; step: string; detail: string }
  | { type: "review_done"; review: Review };

export type CodeEvent =
  | { type: "code_task"; id: string; branch: string; project: string }
  | { type: "code_step"; step: string; detail: string }
  | { type: "code_test"; ok: boolean; where: string; seconds: number; output: string }
  | { type: "code_done"; task: CodeTask }
  | { type: "code_answer"; content: string }
  | { type: "code_clarify"; question: string }
  | { type: "briefing"; step: string };

// ---------- self-improvement (core/skills.py, core/finetune.py) ----------
export interface Skill {
  name: string;
  description: string;
  code: string;
  test: string;
  params: { properties: Record<string, { type: string; enum?: unknown[]; description?: string }>; required: string[] };
  status: "draft" | "pending" | "approved" | "rejected" | "failed";
  request: string | null;
  test_output: string | null;
  attempts: number;
  uses: number;
  last_used: string | null;
  created_at: string;
  updated_at: string;
}

/** Phase 19: written guides (core/guides.py). */
export interface Guide {
  name: string;
  title: string;
  use_for: string;
  for: string;
  body: string;
  source: "builtin" | "imported" | "learned" | "nightly";
  words: string[];
  enabled: boolean;
  status: "pending" | "approved" | "rejected";
  origin: string;
  created_at: string;
  chars: number;
}

/** Phase 20: learning nights (core/nightly.py). */
export interface NightScore {
  score: number;
  total?: number;
  by_kind: Record<string, number>;
}

export interface NightFix {
  id: string;
  kind: string;
  target: "lesson" | "guide" | "code";
  text: string;
  status: "kept" | "dropped" | "failed" | "undone" | "coder";
  before: Partial<NightScore>;
  after: Partial<NightScore>;
  reason: string;
  created_at: string;
}

export interface NightCard {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "done" | "stopped" | "failed" | "running";
  reason: string;
  steps: string[];
  mistakes: Record<string, number>;
  eval: { before: NightScore; after: NightScore } | null;
  practice: { all: NightScore | null; before: NightScore; after: NightScore } | null;
  fixes: NightFix[];
  tried: number;
  kept: number;
  dropped: number;
  code_task: { kind: string; status: string; id: string } | null;
  proposed: { kind: string; count: number } | null;
  quiz: NightQuiz | null;
}

/** Phase 21: the cloud grader's part of a night (core/nightly.py `quiz_night`). */
export interface QuizScore {
  score: number;
  total: number;
  by_kind: Record<string, number>;
}
export interface RealGrade {
  key: string;
  score: number;
  comment: string;
  question: string;
  answer: string;
  grader: string;
}
export interface NightQuiz {
  status: string;
  grader?: string;
  anchors?: string;
  all?: QuizScore;
  before?: QuizScore;
  after?: QuizScore;
  real?: RealGrade[];
  real_count?: number;
  calls?: number;
  new_questions?: number;
}

export interface Nightly {
  last: NightCard | null;
  trend: { date: string; score: number; by_kind: Record<string, number> }[];
  chart: string;
  quiz_trend: { date: string; score: number; by_kind: Record<string, number> }[];
  quiz_chart: string;
  checks: { kind: string; status: string; count: number }[];
  in_use: NightFix[];
  running: boolean;
}

export interface GuideDraft {
  title: string;
  use_for: string;
  words: string[];
  body: string;
  origin: string;
  original_chars: number;
}

export type SkillEvent =
  | { type: "skill"; stage: "writing"; attempt: number }
  | { type: "skill"; stage: "tested"; attempt: number; ok: boolean; output: string }
  | { type: "skill_done"; skill: Skill }
  | { type: "skill_suggestion"; idea: string };

export interface TrainingItem {
  message_id: string;
  prompt: string;
  answer: string;
  rating: number;
  correction: string | null;
  lang: string;
  personal: number;
  include: number;
}

export interface EvalSummary {
  model: string;
  score: number;
  total: number;
  by_kind: Record<string, number>;
  of_kind: Record<string, number>;
  avg_seconds: number;
}

export interface Training {
  items: TrainingItem[];
  generated: Record<string, number> | null;
  trained: { base: string; examples: number; epochs: number; train_loss: number; eval_loss: number; minutes: number } | null;
  losses: { step: number; loss: number; epoch: number }[];
  gguf_mb: number | null;
  model: string;
  in_ollama: boolean;
  default_model: string;
  eval: EvalSummary[];
}

export type StudyLevel = "beginner" | "intermediate" | "advanced";

export interface StudyTopic {
  id: string;
  name: string;
  level: StudyLevel;
  exam_date: string | null;
  lang: "en" | "fr";
  status: "building" | "ready" | "failed";
  note: string;
  research_id: string | null;
  created_at: string;
  cards: number;
  due: number;
  running: boolean;
}

export interface StudyCard {
  id: string;
  topic_id: string;
  question: string;
  answer: string;
  type: "open" | "mcq";
  wrong: string[];
  evidence: string;
  source_title: string;
  source_url: string;
  box: number;
  due: string;
  reviews: number;
  lapses: number;
}

/** A card to review: no answer until it is answered or revealed. */
export interface ReviewCard {
  id: string;
  topic: string;
  question: string;
  type: "open" | "mcq";
  box: number;
  choices: string[];
}

export interface StudyAnswer {
  id: string;
  answer: string;
  evidence: string;
  source_title: string;
  source_url: string;
  box: number;
  due: string;
  correct?: boolean;
}

export type StudyEvent =
  | { type: "study"; stage: "research"; topic: string }
  | { type: "study"; stage: "cards"; done: number; total: number; cards: number }
  | { type: "study"; stage: "done"; topic_id: string; cards: number };

export type ResearchEvent =
  | { type: "research"; stage: "plan"; queries: string[] }
  | { type: "research"; stage: "search"; query: string; news: boolean; hits: number }
  | { type: "research"; stage: "read"; url: string; title: string; ok: boolean }
  | { type: "research"; stage: "section"; index: number; total: number; question: string }
  | { type: "research"; stage: "write"; part: string };

// Events streamed by /api/chat and /api/research (see core/agent.py, core/research.py).
export type ChatEvent =
  | { type: "conversation"; id: string }
  | { type: "memories_used"; items: Pick<Memory, "id" | "kind" | "content">[] }
  | { type: "model_choice"; cloud: boolean; mode: ModelMode; why: string }
  | { type: "thinking"; agent: string; step: number }
  | { type: "model"; agent: string; provider: string; model: string; seconds: number }
  | { type: "tool_call"; agent: string; id: string; tool: string; args: Record<string, unknown> }
  | { type: "tool_result"; agent: string; id: string; tool: string; result: string }
  | { type: "approval"; id: string; tool: string; args: Record<string, unknown>; tier: number; agent: string }
  | { type: "approval_decided"; id: string; status: string }
  | { type: "answer"; message_id: string; content: string; models: string[]; web?: boolean; listen?: boolean; choices?: string[]; building?: boolean }
  | { type: "memories_saved"; items: Pick<Memory, "id" | "kind" | "content">[] }
  | ResearchEvent
  | { type: "research_saved"; id: string; title: string; kind: string; sources: number }
  | CodeEvent
  | ReviewEvent
  | SkillEvent
  | StudyEvent
  | { type: "study_topic"; id: string }
  | { type: "guides_used"; items: string[] }
  | { type: "error"; message: string }
  | { type: "done" };

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let detail = `${r.status} ${r.statusText}`;
    try {
      detail = (await r.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return r.json() as Promise<T>;
}

export const api = {
  health: () => req<Health>("GET", "/api/health"),
  warm: () => req<{ ok: boolean }>("POST", "/api/warm"),
  mcp: () => req<McpStatus>("GET", "/api/mcp"),
  mcpConnect: (name: string) => req<Connector>("POST", `/api/mcp/${name}/connect`),
  usage: () =>
    req<{ models: UsageRow[]; providers: ProviderStatus[]; ranking: Record<"chat" | "code", RankRow[]> }>(
      "GET", "/api/usage"),

  conversations: () => req<Conversation[]>("GET", "/api/conversations"),
  messages: (cid: string) => req<Message[]>("GET", `/api/conversations/${cid}/messages`),
  patchConversation: (cid: string, patch: Partial<Pick<Conversation, "title" | "allow_cloud" | "model_mode">>) =>
    req<Conversation>("PATCH", `/api/conversations/${cid}`, patch),
  deleteConversation: (cid: string) => req("DELETE", `/api/conversations/${cid}`),

  feedback: (message_id: string, rating: 1 | -1, correction?: string) =>
    req<{ ok: boolean; lesson: Memory | null }>("POST", "/api/feedback", { message_id, rating, correction }),

  memories: (kind?: Kind, q?: string) => {
    const p = new URLSearchParams();
    if (kind) p.set("kind", kind);
    if (q) p.set("q", q);
    return req<Memory[]>("GET", `/api/memories?${p}`);
  },
  addMemory: (m: { kind: Kind; content: string; pinned: boolean }) => req<Memory>("POST", "/api/memories", m),
  patchMemory: (id: string, patch: Partial<Pick<Memory, "kind" | "content" | "pinned">>) =>
    req<Memory>("PATCH", `/api/memories/${id}`, patch),
  deleteMemory: (id: string) => req("DELETE", `/api/memories/${id}`),

  approvals: (status?: string) => req<Approval[]>("GET", `/api/approvals${status ? `?status=${status}` : ""}`),
  decide: (id: string, approved: boolean) => req("POST", `/api/approvals/${id}`, { approved }),

  library: (q?: string, kind?: string) => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (kind) p.set("kind", kind);
    return req<ResearchItem[]>("GET", `/api/library?${p}`);
  },
  libraryItem: (id: string) => req<ResearchItem>("GET", `/api/library/${id}`),
  deleteResearch: (id: string) => req("DELETE", `/api/library/${id}`),

  watches: () => req<{ watches: Watch[]; unread: number; running: string[] }>("GET", "/api/watches"),
  addWatch: (topic: string, interval_hours: number) => req<Watch>("POST", "/api/watches", { topic, interval_hours }),
  patchWatch: (id: string, patch: Partial<Pick<Watch, "topic" | "interval_hours" | "enabled">>) =>
    req<Watch>("PATCH", `/api/watches/${id}`, patch),
  deleteWatch: (id: string) => req("DELETE", `/api/watches/${id}`),
  runWatch: (id: string) => req("POST", `/api/watches/${id}/run`),

  projects: () => req<{ docker: boolean; projects: Project[] }>("GET", "/api/projects"),
  codeTasks: () => req<CodeTask[]>("GET", "/api/code/tasks"),
  codeTask: (id: string) => req<CodeTask>("GET", `/api/code/tasks/${id}`),
  mergeTask: (id: string) => req<{ message: string }>("POST", `/api/code/tasks/${id}/merge`),
  buildStatus: (cid: string) => req<BuildStatus>("GET", `/api/conversations/${cid}/build`),
  pushTask: (id: string) => req<{ message: string }>("POST", `/api/code/tasks/${id}/push`),
  openPr: (id: string) => req<{ url: string }>("POST", `/api/code/tasks/${id}/pr`),
  discardTask: (id: string) => req("DELETE", `/api/code/tasks/${id}`),

  prReviews: () => req<Review[]>("GET", "/api/reviews"),
  prReview: (id: string) => req<Review>("GET", `/api/reviews/${id}`),
  editReview: (id: string, patch: { summary?: string; comments?: Pick<ReviewComment, "id" | "comment">[] }) =>
    req<Review>("PATCH", `/api/reviews/${id}`, patch),
  postReview: (id: string) => req<{ ok: boolean; status: string }>("POST", `/api/reviews/${id}/post`),
  discardReview: (id: string) => req("DELETE", `/api/reviews/${id}`),

  today: () => req<Today>("GET", "/api/today"),
  readNotifications: () => req("POST", "/api/notifications/read"),
  pc: () => req<PcHealth>("GET", "/api/pc"),
  reliability: () => req<Reliability>("GET", "/api/reliability"),
  healthCheck: () => req("POST", "/api/reliability/check"),
  backupNow: () => req("POST", "/api/backups"),
  restore: (date: string) => req<{ message: string }>("POST", "/api/backups/restore", { date }),
  addJob: (request: string) => req<Job>("POST", "/api/jobs", { request }),
  setJob: (id: string, enabled: boolean) => req<Job>("PATCH", `/api/jobs/${id}`, { enabled }),
  deleteJob: (id: string) => req("DELETE", `/api/jobs/${id}`),
  runJob: (id: string) => req("POST", `/api/jobs/${id}/run`),
  recap: (id: string) => req<RecapData>("GET", `/api/recap/${id}`),
  recapSuggestion: (key: string, action: "keep" | "delete" | "done" | "dismiss") =>
    req<{ ok: boolean }>("POST", `/api/recap/suggestions/${encodeURIComponent(key)}`, { action }),
  pause: (paused: boolean) => req<{ paused: boolean }>("POST", "/api/pause", { paused }),

  skills: () => req<{ docker: boolean; skills: Skill[] }>("GET", "/api/skills"),
  runSkill: (name: string, args: Record<string, unknown>) =>
    req<{ result: unknown }>("POST", `/api/skills/${name}/run`, { args }),
  deleteSkill: (name: string) => req("DELETE", `/api/skills/${name}`),
  guides: () => req<{ guides: Guide[]; kinds: Record<string, string> }>("GET", "/api/guides"),
  nightly: () => req<Nightly>("GET", "/api/nightly"),
  runNight: () => req("POST", "/api/nightly/run"),
  undoNightFix: (id: string) => req<NightFix>("POST", `/api/nightly/fixes/${id}/undo`),
  importGuide: (body: { text?: string; url?: string; confirmed?: boolean }) =>
    req<{ download?: string; max_kb?: number; draft?: GuideDraft }>("POST", "/api/guides/import", body),
  saveGuide: (draft: Omit<GuideDraft, "original_chars">) => req<Guide>("POST", "/api/guides", draft),
  switchGuide: (name: string, enabled: boolean) => req("PATCH", `/api/guides/${name}`, { enabled }),
  reviewGuide: (name: string) => req("POST", `/api/guides/${name}/review`),
  deleteGuide: (name: string) => req("DELETE", `/api/guides/${name}`),
  training: () => req<Training>("GET", "/api/training"),
  setTrainingItem: (id: string, include: boolean) => req("PATCH", `/api/training/items/${id}`, { include }),

  study: () => req<{ topics: StudyTopic[]; due: number }>("GET", "/api/study"),
  studyCards: (topicId: string) => req<StudyCard[]>("GET", `/api/study/topics/${topicId}/cards`),
  setExamDate: (topicId: string, exam_date: string) =>
    req<StudyTopic>("PATCH", `/api/study/topics/${topicId}`, { exam_date }),
  deleteTopic: (topicId: string) => req("DELETE", `/api/study/topics/${topicId}`),
  review: (topicId?: string, practice = false) => {
    const p = new URLSearchParams();
    if (topicId) p.set("topic_id", topicId);
    if (practice) p.set("practice", "true");
    return req<ReviewCard[]>("GET", `/api/study/review?${p}`);
  },
  answerCard: (id: string, choice: string) => req<StudyAnswer>("POST", `/api/study/cards/${id}/answer`, { choice }),
  revealCard: (id: string) => req<StudyAnswer>("POST", `/api/study/cards/${id}/reveal`),
  gradeCard: (id: string, grade: "yes" | "almost" | "no") =>
    req<StudyAnswer>("POST", `/api/study/cards/${id}/grade`, { grade }),
  badCard: (id: string) => req("DELETE", `/api/study/cards/${id}`),

  voice: () => req<{ state: string; hotkey?: string; wake_word?: boolean; models: boolean }>("GET", "/api/voice"),
  phone: () => req<PhoneStatus>("GET", "/api/phone"),
  phoneTest: () => req("POST", "/api/phone/test"),
  github: () => req<GitHubStatus>("GET", "/api/github"),
  githubCheck: () => req<GitHubStatus & { new: number }>("POST", "/api/github/check"),
  githubAction: (id: string, name: string) => req<{ ok: boolean; status: string }>("POST", `/api/github/alerts/${id}/${name}`),
  transcribe: async (audio: Blob) => {
    const r = await fetch("/api/voice/transcribe", { method: "POST", body: audio });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `error ${r.status}`);
    return (await r.json()) as { text: string; language: string };
  },
  /** One sentence part of an answer as audio, and how many parts the answer has. */
  speak: async (text: string, language: string, part = 0) => {
    const r = await fetch("/api/voice/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language: language === "fr" ? "fr" : "en", part }),
    });
    if (!r.ok) throw new Error(`speak failed: ${r.status}`);
    return { audio: await r.blob(), parts: Number(r.headers.get("X-Parts") ?? 1) };
  },
};

export interface Connector {
  name: string;
  description: string;
  connected: boolean;
  error: string;
  tools: { name: string; tier: number }[];
}

export interface McpStatus {
  server: { url: string; token_set: boolean };
  connectors: Connector[];
}

/** A GitHub alert (core/watcher.py) and the buttons it offers. */
export interface GitHubAlert {
  id: string;
  kind: "ci_failed" | "issue" | "pr" | "notification";
  repo: string;
  headline: string;
  title: string;
  url: string;
  branch: string;
  author: string;
  own: boolean;
  status: string;
  note: string;
  task_id: string;
  created_at: string;
  actions: { name: string; label: string }[];
}

export interface GitHubStatus {
  enabled: boolean;
  login: string;
  repos: string[];
  every_minutes: number;
  quiet_hours: string;
  last_ok: string;
  error: string;
  alerts: GitHubAlert[];
}

export interface PhoneStatus {
  tailscale: { installed: boolean; online: boolean; url: string; error?: string };
  dashboard_url: string;
  ntfy: { enabled: boolean; topic: string; server: string; subscribe: string; app_link: string };
}

/** Build the daily briefing now, with live steps. */
export function streamBriefing(onEvent: (e: ChatEvent) => void): Promise<void> {
  return streamEvents("/api/briefing", {}, onEvent);
}

/** Run a coding task (change code) or a code question, with live events. */
export function streamCode(
  body: { task?: string; question?: string; project?: string; allow_cloud?: boolean },
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  return streamEvents(body.task ? "/api/code" : "/api/code/ask", body, onEvent);
}

/** Review a pull request (checks + draft), with live events. */
export function streamReview(body: { number: number; repo?: string }, onEvent: (e: ChatEvent) => void): Promise<void> {
  return streamEvents("/api/reviews", body, onEvent);
}

/** Write a new skill (request) or ask again for approval of one (name), with live events. */
export function streamSkill(
  body: { request: string; allow_cloud?: boolean } | { review: string },
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  return "review" in body
    ? streamEvents(`/api/skills/${body.review}/review`, {}, onEvent)
    : streamEvents("/api/skills", body, onEvent);
}

/** Make a study topic's cards (new topic, or `rebuild` an existing one), with live events. */
export function streamStudy(
  body: { topic: string; level: StudyLevel; exam_date?: string; language: string } | { rebuild: string },
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  return "rebuild" in body
    ? streamEvents(`/api/study/topics/${body.rebuild}/build`, {}, onEvent)
    : streamEvents("/api/study/topics", body, onEvent);
}

/** Send a chat message and receive the run's events as they happen. */
export function streamChat(
  body: { message: string; conversation_id?: string; model_mode?: ModelMode },
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  return streamEvents("/api/chat", body, onEvent);
}

/** Run a web research (quick answer or deep report) and receive its events live. */
export function streamResearch(
  body: { question: string; deep: boolean; allow_cloud?: boolean },
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  return streamEvents("/api/research", body, onEvent);
}

async function streamEvents(url: string, body: unknown, onEvent: (e: ChatEvent) => void): Promise<void> {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok || !r.body) throw new Error(`request failed: ${r.status}`);
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)) as ChatEvent);
      }
    }
  }
}
