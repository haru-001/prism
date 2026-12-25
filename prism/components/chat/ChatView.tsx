"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { RinneScene } from "@/components/rinne/RinneScene";
import { RinneBubble } from "@/components/rinne/RinneBubble";
import { useRinne } from "@/components/rinne/RinneProvider";
import { preloadFigure } from "@/lib/client/rinne-load";
import { rinneLine, videoErrorScene } from "@/lib/rinne-lines";
import type { VideoTaskView } from "@/lib/video";
import { ArrowDown, Check, ChevronDown, Clock3, Code2, Download, Eye, FileDown, GitBranch, HeartPulse, Menu, Palette, PencilLine, RotateCcw, ScrollText, Trash2, X } from "lucide-react";
import type { ChatMsg, Conversation, ModelGroup, Preset } from "@/lib/types";
import { api, readEvents, uid, notifyDbDown } from "@/lib/client/api";
import { fetchConv, peekConv, putConv, takeInitial } from "@/lib/client/convCache";
import { takeChatDraft } from "@/lib/client/handoff";
import { copy, fill, personaRole, personaSelf } from "@/lib/copy";
import { useApp } from "../AppContext";
import { IdolAvatar } from "../Logo";
import { toast } from "../ui";
import { ModelPicker, type Picked } from "./ModelPicker";
import { RinnePeek } from "../rinne/RinnePeek";
import { Composer, resolveService, serviceLabel, type ImageOpts, type VideoCfgView, type VideoOpts } from "./Composer";
import { Coach, MessageItem, loadMarkdown } from "./MessageItem";

function firstModel(catalog: ModelGroup[], wantImage: boolean, prefer?: string): Picked | undefined {
  const live = catalog.filter((g) => !g.disabled);
  if (prefer) {
    for (const g of live) {
      const m = g.models.find((x) => x.id === prefer);
      if (m && m.caps.includes("image") === wantImage) return { model: m.id, channelId: g.channelId };
    }
  }
  for (const g of live) {
    const m = g.models.find((x) => (wantImage ? x.caps.includes("image") : !x.caps.includes("image")));
    if (m) return { model: m.id, channelId: g.channelId };
  }
  return undefined;
}

/** 任务标签「HF · owner/name」「智谱 · cogvideox-flash」去掉前缀，放在消息的线路位置（标题已经写了是哪家） */
function shortLabel(l?: string) {
  return l ? l.replace(/^(HF|智谱) · /, "") : undefined;
}

function Num({ n }: { n: number }) {
  return <span className="num shadow">{n}</span>;
}

/**
 * 一次待执行的发送（对话 / 生图）。生成中再发的内容先排进队列，当前生成完依次执行；
 * 模型、系统提示词、温度、生图参数都在按下发送时定格，排队期间改设置不影响已排队的。
 * 视频是异步任务（提交后服务端生成），不进队列、直接提交。
 */
interface SendJob {
  id: string;
  kind: "chat" | "image";
  conv: { id: string; t: string };
  /** 队列里显示的预览文本 */
  label: string;
  /** 要追加的用户消息（重新生成时没有） */
  user?: ChatMsg;
  /** 执行时把当前消息列表变成生成用的基底（编辑重发 / 重新生成靠它把旧段标成旧分支） */
  prepare?: (list: ChatMsg[]) => ChatMsg[];
  models?: Picked[];
  imageModel?: Picked;
  imageOpts?: ImageOpts;
  prompt?: string;
  /** 新分支起点指向的旧分支 id（编辑重发 / 重新生成时） */
  replaces?: string;
  system: string;
  temperature: number;
}

/** 把 from 起还没被取代的消息标成旧分支（保留、不进上下文）；已经是旧分支的保持原样，嵌套分叉不互相覆盖 */
function supersedeFrom(list: ChatMsg[], from: number, branchId: string): { list: ChatMsg[]; count: number } {
  let count = 0;
  const out = list.map((m, i) => {
    if (i < from || m.superseded) return m;
    count++;
    // replaces 保留：这条如果本身是内层分叉的起点，恢复回来后还能再恢复内层分支
    return { ...m, superseded: true, branch: branchId };
  });
  return { list: out, count };
}

export function ChatView({ id: initialId, initial }: { id?: string; initial?: Promise<Conversation | null> }) {
  const app = useApp();
  const { catalog, settings, ready, seen, markTip, name, channels } = app;
  const { outfit: rinneOutfit } = useRinne();

  const [convId, setConvId] = useState<string>(initialId || "");
  const [loaded, setLoaded] = useState(!initialId);
  const [notFound, setNotFound] = useState(false);
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [title, setTitle] = useState("");
  const [createdAt, setCreatedAt] = useState(Date.now());
  const [system, setSystem] = useState("");
  const [temperature, setTemperature] = useState(0.7);
  const [mode, setModeState] = useState<"chat" | "image" | "video">("chat");
  const [videoOpts, setVideoOpts] = useState<VideoOpts>({ mode: "t2v", service: "", duration: 3, aspect: "16:9", images: [null, null] });
  /** 视频服务配置：undefined = 还没读；null = 读失败 */
  const [videoCfg, setVideoCfg] = useState<VideoCfgView | null | undefined>(undefined);
  const [chatModel, setChatModel] = useState<Picked>();
  const [imageModel, setImageModel] = useState<Picked>();
  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<string[]>([]);
  const [imageOpts, setImageOpts] = useState<ImageOpts>({ size: "1024x1024", n: 1, quality: "", refs: [] });
  const [streaming, setStreaming] = useState(false);
  const [firstImageTip, setFirstImageTip] = useState(false);
  /** 并排对比：主模型之外再挑的模型 */
  const [compare, setCompare] = useState<Picked[]>([]);
  const [exportOpen, setExportOpen] = useState(false);
  /** 用户往上翻了（新内容在下面）：显示「回到底部」 */
  const [showJump, setShowJump] = useState(false);
  /** 发送队列：生成中发出的对话 / 生图先排在这里，依次执行 */
  const [queue, setQueue] = useState<SendJob[]>([]);
  /** 展开着的旧分支 */
  const [branchOpen, setBranchOpen] = useState<Record<string, boolean>>({});

  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);
  const fileRef = useRef<HTMLInputElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const msgsRef = useRef<ChatMsg[]>([]);
  const queueRef = useRef<SendJob[]>([]);
  /** 有一轮生成正在跑（streaming 的同步版，队列调度靠它，避免闭包里拿到旧值） */
  const busyRef = useRef(false);
  /** 保存串行化：队列连续执行时，上一轮的保存没落地之前不发下一轮的，免得旧的覆盖新的 */
  const saveChainRef = useRef<Promise<void>>(Promise.resolve());
  /** 保存时要用的最新设置（异步完成时闭包里的可能是旧的） */
  const metaRef = useRef({ chatModel, system, temperature, createdAt });
  metaRef.current = { chatModel, system, temperature, createdAt };

  /** 消息列表的唯一入口：ref 同步更新，队列下一轮立刻能拿到上一轮的完整结果，不等渲染 */
  function updateMessages(fn: (list: ChatMsg[]) => ChatMsg[]) {
    msgsRef.current = fn(msgsRef.current);
    setMessages(msgsRef.current);
  }
  function updateQueue(next: SendJob[]) {
    queueRef.current = next;
    setQueue(next);
  }
  /** 正在轮询的视频任务：消息 id → 定时器；组件卸载时全部停掉（服务端照常生成，回来时接着查） */
  const pollsRef = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const aliveRef = useRef(true);
  useEffect(() => {
    aliveRef.current = true;
    const polls = pollsRef.current;
    return () => {
      aliveRef.current = false;
      polls.forEach((t) => clearTimeout(t));
      polls.clear();
    };
  }, []);

  // 空闲时预加载 Markdown 渲染模块（第一条回答出来时就不用再等它下载）
  useEffect(() => {
    const go = () => void loadMarkdown().catch(() => {});
    const w = window as Window & { requestIdleCallback?: (cb: () => void) => number };
    if (initialId) go();
    else if (w.requestIdleCallback) w.requestIdleCallback(go);
    else setTimeout(go, 1500);
  }, [initialId]);

  // 加载已有对话：优先用本页缓存（立刻显示），再用服务端随页面一起发来的数据，最后才单独请求
  useEffect(() => {
    if (!initialId) return;
    let alive = true;
    const apply = (c: Conversation) => {
      // 提交到一半就刷新（还没拿到任务 id）的视频：标成失败，可以点重试
      c = {
        ...c,
        messages: c.messages.map((m) =>
          m.mode === "video" && m.pending && !m.task?.id ? { ...m, pending: false, error: { title: "提交中断", message: "页面在提交时被刷新或关闭了，这次没有交出去。可以点重试。", kind: "bad" } } : m,
        ),
      };
      updateMessages(() => c.messages);
      setTitle(c.title);
      setCreatedAt(c.createdAt);
      setSystem(c.system || "");
      if (c.temperature != null) setTemperature(c.temperature);
      if (c.model) setChatModel((p) => p || { model: c.model! });
      setLoaded(true);
      // 刷新页面前还在生成的视频：接着查进度
      for (const m of c.messages) if (m.mode === "video" && m.pending && m.task?.id) pollVideo(m.id, m.task.id, { id: c.id, t: c.title });
    };
    const cached = peekConv(initialId);
    if (cached) apply(cached);
    const fromServer = takeInitial(initial);
    const p = fromServer
      ? Promise.resolve(fromServer).then((c) => {
          if (c) putConv(c);
          return c;
        })
      : fetchConv(initialId);
    p.then((c) => {
      if (!alive) return;
      if (!c) {
        if (!cached) {
          setNotFound(true);
          setLoaded(true);
        }
        return;
      }
      if (!cached || (c.updatedAt || 0) > (cached.updatedAt || 0)) apply(c);
    }).catch(() => {
      if (!alive || cached) return;
      setNotFound(true);
      setLoaded(true);
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialId]);

  // 默认模型
  useEffect(() => {
    if (!ready) return;
    setTemperature((t) => (initialId ? t : settings.temperature));
    setChatModel((p) => {
      if (p && catalog.some((g) => g.models.some((m) => m.id === p.model))) return p;
      return firstModel(catalog, false, settings.defaultModel) || p;
    });
    setImageModel((p) => p || firstModel(catalog, true, settings.defaultImageModel));
  }, [ready, catalog, settings.defaultModel, settings.defaultImageModel, settings.temperature, initialId]);

  // 新对话的空白页：空闲时在后台读一次最新的预设（不挡首屏）。
  // 页面可能是另一个实例渲染的，它缓存里的预设可能还没包含刚在设置页加的那条。
  const { revalidatePresets } = app;
  const emptyPage = !initialId && !messages.length;
  useEffect(() => {
    if (!emptyPage) return;
    const w = window as Window & { requestIdleCallback?: (cb: () => void) => number; cancelIdleCallback?: (id: number) => void };
    if (w.requestIdleCallback) {
      const id = w.requestIdleCallback(() => void revalidatePresets());
      return () => w.cancelIdleCallback?.(id);
    }
    const t = setTimeout(() => void revalidatePresets(), 300);
    return () => clearTimeout(t);
  }, [emptyPage, revalidatePresets]);

  // 自动滚到底
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const loadVideoCfg = useCallback(() => {
    api<{ config: VideoCfgView }>("/api/video/config")
      .then((r) => setVideoCfg(r.config))
      .catch(() => setVideoCfg(null));
  }, []);

  const setMode = useCallback(
    (m: "chat" | "image" | "video") => {
      setModeState(m);
      if (m === "image" && !imageModel) setImageModel(firstModel(catalog, true, settings.defaultImageModel));
      if (m === "video") loadVideoCfg();
    },
    [imageModel, catalog, settings.defaultImageModel, loadVideoCfg],
  );

  // 从提示词库 / 画图页「发到对话」带过来的内容：新对话打开时填进输入框（只取一次）
  const draftTaken = useRef(false);
  useEffect(() => {
    if (initialId || !ready || draftTaken.current) return;
    draftTaken.current = true;
    const d = takeChatDraft();
    if (!d) return;
    setMode(d.mode);
    setInput(d.text);
    if (d.images?.length) {
      if (d.mode === "image") setImageOpts((o) => ({ ...o, refs: d.images!.slice(0, 4) }));
      else setAttachments(d.images.slice(0, 4));
    }
    setTimeout(() => textRef.current?.focus(), 0);
  }, [initialId, ready, setMode]);

  const current = mode === "image" ? imageModel : chatModel;
  const hasModels = catalog.some((g) => !g.disabled && g.models.length);
  const showIntro = ready && loaded && !messages.length && hasModels && !seen("chat-intro");

  // ===== 保存对话 =====
  function save(msgs: ChatMsg[], id: string, t: string) {
    const meta = metaRef.current;
    const conv: Conversation = {
      id,
      title: t,
      hasImage: msgs.some((m) => m.mode === "image" || m.mode === "video"),
      model: meta.chatModel?.model,
      system: meta.system || undefined,
      temperature: meta.temperature,
      // 还在生成的视频也存下来（带着任务 id），刷新或换设备打开时能接着查进度；
      // 旧分支（superseded）照常存，刷新后还在
      messages: msgs.filter((m) => !m.pending || (m.mode === "video" && !!m.task?.id)),
      createdAt: meta.createdAt,
      updatedAt: Date.now(),
    };
    // 先更新左栏和本页缓存（乐观更新），再写服务端
    putConv(conv);
    app.setConversations((list) => {
      const m = { id, title: t, hasImage: conv.hasImage, model: conv.model, createdAt: meta.createdAt, updatedAt: conv.updatedAt };
      return [m, ...list.filter((c) => c.id !== id)];
    });
    // 写服务端串行排队：队列里连续几轮完成时，保存按完成顺序落地，不互相覆盖
    const put = (): Promise<void> =>
      api(`/api/conversations/${id}`, { method: "PUT", body: conv }).then(
        () => undefined,
        (e) => toast("对话保存失败：" + (e as Error).message, "err"),
      );
    saveChainRef.current = saveChainRef.current.then(put, put);
    return saveChainRef.current;
  }

  function ensureConv(firstText: string) {
    let id = convId;
    let t = title;
    if (!id) {
      id = uid();
      setConvId(id);
      window.history.replaceState(null, "", `/c/${id}`);
    }
    if (!t) {
      t = firstText.replace(/\s+/g, " ").trim().slice(0, 30) || "新对话";
      setTitle(t);
    }
    return { id, t };
  }

  function patch(id: string, p: Partial<ChatMsg> | ((m: ChatMsg) => Partial<ChatMsg>)) {
    updateMessages((list) => list.map((m) => (m.id === id ? { ...m, ...(typeof p === "function" ? p(m) : p) } : m)));
  }

  // ===== 对话 =====
  /**
   * 发一轮对话（由队列调度调用，streaming 状态和保存都在调度里统一处理）。
   * 多个模型时各自独立流式输出，同一组回答带同一个 group；第一个默认「选用」，其余 alt=true（不进后续上下文）。
   * history 是生成用的基底（含这轮的用户消息、含旧分支，服务端会把旧分支排除出上下文）。
   */
  async function runChat(job: SendJob, history: ChatMsg[]) {
    const same = (a: Picked, b: Picked) => a.model === b.model && (a.channelId || "") === (b.channelId || "");
    const list = (job.models || []).filter((x, i, arr) => arr.findIndex((y) => same(x, y)) === i).slice(0, 4);
    const group = list.length > 1 ? uid() : undefined;
    const assistants: ChatMsg[] = list.map((pk, i) => ({
      id: uid(),
      role: "assistant",
      text: "",
      model: pk.model,
      mode: "chat",
      pending: true,
      createdAt: Date.now(),
      ...(group ? { group, alt: i > 0 } : {}),
      // 重新生成：第一条回答是新分支起点（编辑重发时起点是那条用户消息，不用标在这里）
      ...(job.replaces && !job.user && i === 0 ? { replaces: [job.replaces] } : {}),
    }));
    updateMessages(() => [...history, ...assistants]);
    const ac = new AbortController();
    abortRef.current = ac;
    await Promise.all(assistants.map((a, i) => streamOne(a.id, list[i], history, ac.signal, group, job)));
  }

  async function streamOne(aid: string, pk: Picked, history: ChatMsg[], signal: AbortSignal, group: string | undefined, job: SendJob) {
    let text = "";
    let reasoning = "";
    const images: string[] = [];
    let dirty = false;
    const flush = () => {
      if (!dirty) return;
      dirty = false;
      patch(aid, { text, reasoning: reasoning || undefined, ...(images.length ? { images: [...images] } : {}) });
    };
    const timer = setInterval(flush, 50);
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: pk.model, channelId: pk.channelId, messages: history, system: job.system, temperature: job.temperature }),
        signal,
      });
      if (!res.ok) {
        const j = await res.json().catch(() => ({}));
        notifyDbDown(res.status, j);
        throw new Error(j.error || `请求失败（${res.status}）`);
      }
      await readEvents(res, (ev, data) => {
        const d = data as Record<string, unknown>;
        if (ev === "text") {
          text += d.t as string;
          dirty = true;
        } else if (ev === "reasoning") {
          reasoning += d.t as string;
          dirty = true;
        } else if (ev === "image") {
          // 模型在对话里直接给的图（已经存成站内地址）
          if (typeof d.url === "string" && d.url) images.push(d.url);
          dirty = true;
        } else if (ev === "notice") {
          const n: ChatMsg = { id: uid(), role: "notice", text: d.text as string, createdAt: Date.now() };
          updateMessages((list) => {
            // 并排时把提示放在整组前面，不打断并排
            const i = group ? list.findIndex((m) => m.group === group) : list.findIndex((m) => m.id === aid);
            return i < 0 ? [...list, n] : [...list.slice(0, i), n, ...list.slice(i)];
          });
        } else if (ev === "meta") patch(aid, { channel: d.channel as string });
        else if (ev === "usage") patch(aid, { usage: d as unknown as ChatMsg["usage"] });
        else if (ev === "done") patch(aid, { latencyMs: d.latencyMs as number });
        else if (ev === "error") patch(aid, { error: d as unknown as ChatMsg["error"] });
      });
    } catch (e) {
      if ((e as Error).name !== "AbortError") patch(aid, { error: { title: "请求失败", message: (e as Error).message } });
      else if (!text && !images.length) patch(aid, { text: `*${copy.chat.stopped}*` });
    } finally {
      clearInterval(timer);
      dirty = true;
      flush();
      patch(aid, { pending: false });
    }
  }

  /** 并排回答里选一个作为后续上下文 */
  function choose(group: string, id: string) {
    if (busyRef.current || queueRef.current.length) return;
    const next = msgsRef.current.map((m) => (m.group === group && !m.superseded ? { ...m, alt: m.id !== id } : m));
    updateMessages(() => next);
    void save(next, convId, title);
  }

  function applyPreset(p: Preset) {
    setSystem(p.system);
    if (p.temperature != null) setTemperature(p.temperature);
    toast(`已套用预设「${p.name}」`, "ok");
  }

  // ===== 生图 =====
  async function runImage(job: SendJob, history: ChatMsg[]) {
    const picked = job.imageModel!;
    const prompt = job.prompt || "";
    const opts = job.imageOpts!;
    if (!seen("first-image")) setFirstImageTip(true);
    const aid = uid();
    const assistant: ChatMsg = {
      id: aid,
      role: "assistant",
      text: "",
      mode: "image",
      model: picked.model,
      pending: true,
      imageMeta: { prompt, size: opts.size, n: opts.n, quality: opts.quality || undefined, refs: opts.refs },
      createdAt: Date.now(),
      ...(job.replaces && !job.user ? { replaces: [job.replaces] } : {}),
    };
    updateMessages(() => [...history, assistant]);
    const ac = new AbortController();
    abortRef.current = ac;
    try {
      const r = await api<{
        images?: string[];
        channel?: string;
        latencyMs?: number;
        notices?: { text: string }[];
        revisedPrompt?: string;
        error?: ChatMsg["error"];
      }>("/api/images", {
        body: { model: picked.model, channelId: picked.channelId, prompt, size: opts.size, n: opts.n, quality: opts.quality || undefined, refs: opts.refs, convId: job.conv.id },
        signal: ac.signal,
      });
      const notices: ChatMsg[] = (r.notices || []).map((n) => ({ id: uid(), role: "notice", text: n.text, createdAt: Date.now() }));
      updateMessages((list) => {
        const result = { images: r.images, channel: r.channel, latencyMs: r.latencyMs, error: r.error, text: r.revisedPrompt || "" };
        const i = list.findIndex((m) => m.id === aid);
        // 生成期间这条占位消息可能已经不在列表里（比如对话被清空、消息被删）。
        // 原来这里会用 i = -1 去切数组，把最后一条消息吃掉；现在把结果补到末尾，图片不丢。
        if (i < 0) return [...list, ...notices, { ...assistant, ...result, pending: false }];
        return [...list.slice(0, i), ...notices, { ...list[i], ...result }, ...list.slice(i + 1)];
      });
    } catch (e) {
      if ((e as Error).name !== "AbortError") patch(aid, { error: { title: "生图失败", message: (e as Error).message } });
      else patch(aid, { error: { title: copy.chat.stopped, message: "上游可能仍在生成，但结果不会保存。" } });
    } finally {
      patch(aid, { pending: false });
    }
  }

  // ===== 视频 =====
  /** 把服务端的任务状态换算成消息要改的字段 */
  function taskPatch(t: VideoTaskView): { state: "pending" | "done" | "failed"; p: Partial<ChatMsg> } {
    if (t.status === "done" && t.result) {
      return { state: "done", p: { pending: false, task: undefined, video: t.result, latencyMs: t.latencyMs, channel: shortLabel(t.label), error: undefined } };
    }
    if (t.status === "failed") {
      const e = t.error || { kind: "unknown", title: "生成失败", message: "没有说明原因。" };
      // Key 的问题：重新读一次视频设置，输入区的「还没添加 Key」提示跟着更新
      if (e.kind === "key" || e.kind === "nokey") loadVideoCfg();
      return {
        state: "failed",
        p: {
          pending: false,
          task: undefined,
          latencyMs: t.latencyMs,
          error: { title: e.title, message: e.message, kind: e.kind, fix: e.kind === "key" || e.kind === "nokey" || e.kind === "space" ? "video" : undefined },
        },
      };
    }
    const p: Partial<ChatMsg> = {
      task: { id: t.id, startedAt: t.startedAt, eta: t.eta, status: t.status, phase: t.phase, queue: t.queue, progress: t.progress, label: t.label },
    };
    return { state: "pending", p };
  }
  /** 把服务端的任务状态写进消息 */
  function applyTask(aid: string, t: VideoTaskView) {
    const r = taskPatch(t);
    patch(aid, r.p);
    return r.state;
  }

  /** 每隔几秒查一次任务状态：第一分钟 2.5 秒一次，之后 4 秒一次；查询失败不算任务失败，接着查 */
  function pollVideo(aid: string, taskId: string, conv: { id: string; t: string }) {
    const polls = pollsRef.current;
    if (polls.has(aid)) return;
    let misses = 0;
    const started = Date.now();
    const tick = async () => {
      if (!aliveRef.current) return;
      let t: VideoTaskView | null = null;
      try {
        t = (await api<{ task: VideoTaskView }>(`/api/video/${taskId}`)).task;
        misses = 0;
      } catch (e) {
        const st = (e as { status?: number }).status;
        if (st === 404) t = { id: taskId, status: "failed", startedAt: started, eta: 0, error: { kind: "unknown", title: "任务不见了", message: (e as Error).message } };
        else if (++misses > 20) t = { id: taskId, status: "failed", startedAt: started, eta: 0, error: { kind: "network", title: "查不到进度", message: "连续多次查询失败，请检查网络后刷新页面。" } };
      }
      if (!aliveRef.current) return;
      const tp = t ? taskPatch(t) : null;
      if (tp) patch(aid, tp.p);
      if (!tp || tp.state === "pending") {
        polls.set(aid, setTimeout(tick, Date.now() - started < 60_000 ? 2500 : 4000));
        return;
      }
      polls.delete(aid);
      if (tp.state === "done") toast(rinneLine(rinneOutfit, "videoDone", new Date(), 1), "ok");
      else toast(rinneLine(rinneOutfit, videoErrorScene(t?.error?.kind), new Date(), 1), "err");
      void save(msgsRef.current, conv.id, conv.t);
    };
    polls.set(aid, setTimeout(tick, 1500));
  }

  /** 视频直接提交（不进发送队列）：user 有值时先把用户消息和占位一起追加到当前列表末尾 */
  async function runVideo(prompt: string, opts: VideoOpts, conv: { id: string; t: string }, user?: ChatMsg) {
    const sel = resolveService(opts, videoCfg);
    const need = opts.mode === "t2v" ? 0 : opts.mode === "i2v" ? 1 : 2;
    const images = opts.images.slice(0, need).filter((x): x is string => !!x);
    const aid = uid();
    const meta: NonNullable<ChatMsg["videoMeta"]> = {
      prompt,
      mode: opts.mode,
      provider: sel.provider,
      space: sel.space,
      duration: sel.provider === "hf" ? opts.duration : undefined,
      aspect: opts.mode === "t2v" ? opts.aspect : undefined,
      images: images.length ? images : undefined,
    };
    const assistant: ChatMsg = {
      id: aid,
      role: "assistant",
      text: "",
      mode: "video",
      model: serviceLabel(sel.provider, sel.space, opts.mode),
      pending: true,
      videoMeta: meta,
      task: { id: "", startedAt: Date.now(), eta: 60, status: "queued", phase: "queue" },
      createdAt: Date.now(),
    };
    updateMessages((list) => [...list, ...(user ? [user] : []), assistant]);
    stickRef.current = true;
    try {
      const r = await api<{ task: VideoTaskView }>("/api/video", { body: { ...meta, images, convId: conv.id, msgId: aid } });
      const { state, p } = taskPatch(r.task);
      patch(aid, p);
      // 立刻存一次（带着任务 id），刷新后能接着查进度
      void save(msgsRef.current, conv.id, conv.t);
      if (state === "pending") pollVideo(aid, r.task.id, conv);
      else if (state === "failed") toast(rinneLine(rinneOutfit, videoErrorScene(r.task.error?.kind), new Date(), 1), "err");
    } catch (e) {
      patch(aid, { pending: false, task: undefined, error: { title: "提交失败", message: (e as Error).message, kind: "bad" } });
      void save(msgsRef.current, conv.id, conv.t);
    }
  }

  function regenVideo(m: ChatMsg) {
    const v = m.videoMeta;
    if (!v) return;
    const service = v.provider === "zhipu" ? "zhipu" : v.space ? `hf:${v.space}` : "";
    void runVideo(
      v.prompt,
      { mode: v.mode, service, duration: v.duration || 3, aspect: v.aspect || "16:9", images: [v.images?.[0] || null, v.images?.[1] || null] },
      { id: convId, t: title },
    );
  }

  /** 把一张图当作首帧，切到「图生视频」 */
  function animateImage(url: string) {
    setMode("video");
    setVideoOpts((o) => ({ ...o, mode: "i2v", service: o.service.startsWith("hf:") ? "" : o.service, images: [url, null] }));
    textRef.current?.focus();
  }

  // ===== 发送队列 =====
  /** 入队并尝试调度：没在生成就立刻执行，生成中就排队等当前完成 */
  function enqueue(job: SendJob) {
    updateQueue([...queueRef.current, job]);
    stickRef.current = true;
    void pump();
  }

  async function pump() {
    if (busyRef.current) return;
    const job = queueRef.current[0];
    if (!job) return;
    updateQueue(queueRef.current.slice(1));
    busyRef.current = true;
    setStreaming(true);
    stickRef.current = true;
    try {
      const base = job.prepare ? job.prepare(msgsRef.current) : [...msgsRef.current, ...(job.user ? [job.user] : [])];
      if (job.kind === "chat") await runChat(job, base);
      else await runImage(job, base);
    } finally {
      busyRef.current = false;
      setStreaming(false);
      abortRef.current = null;
      void save(msgsRef.current, job.conv.id, job.conv.t);
      // 页面已经切走就不接着发排队的了（当前这轮照常完成并保存，和以前一致）
      if (aliveRef.current) void pump();
      else updateQueue([]);
    }
  }

  function cancelQueued(id: string) {
    updateQueue(queueRef.current.filter((j) => j.id !== id));
  }

  /** 把排队中的一条取回输入框改（改完再发会重新排到队尾） */
  function pullBack(job: SendJob) {
    if (input.trim() || attachments.length || imageOpts.refs.length) return toast("输入框里还有内容，先发掉或清空再取回");
    cancelQueued(job.id);
    setMode(job.kind);
    setInput(job.label);
    if (job.kind === "image") setImageOpts(job.imageOpts || { size: "1024x1024", n: 1, quality: "", refs: [] });
    else setAttachments(job.user?.images || []);
    setTimeout(() => textRef.current?.focus(), 0);
  }

  // ===== 发送 =====
  function send(override?: { text?: string; mode?: "chat" | "image" }) {
    if (!loaded) return toast("对话还在加载，稍等一下");
    // 发出去之前先把接下来要用的半身像（思考、出错、生图）下载解码好，切换时不会空一下
    for (const m of ["thinking", "error", "imaging", ...(mode === "video" ? (["waiting", "success"] as const) : [])] as const) void preloadFigure(rinneOutfit, m, "chat").catch(() => {});
    let text = (override?.text ?? input).trim();
    if (!text && !(mode === "video" && videoOpts.mode !== "t2v")) return;
    let m = override?.mode ?? mode;
    if (/^\/(视频|video)(\s|$)/i.test(text)) {
      text = text.replace(/^\/(视频|video)\s*/i, "").trim();
      m = "video";
      if (videoCfg === undefined) loadVideoCfg();
      if (!text && videoOpts.mode === "t2v") return toast("请在 /视频 后面写上画面描述");
    } else if (/^\/(图|img|image)\s*/i.test(text)) {
      text = text.replace(/^\/(图|img|image)\s*/i, "").trim();
      m = "image";
      if (!text) return toast("请在 /图 后面写上画面描述");
    }
    if (m !== "video" && queueRef.current.length >= 20) return toast("队列已满（20 条），等前面发完或取消几条再发");
    if (m === "video") {
      // 视频是异步任务：生成中也能直接提交，不排队
      const opts = { ...videoOpts, images: [...videoOpts.images] };
      const need = opts.mode === "t2v" ? 0 : opts.mode === "i2v" ? 1 : 2;
      if (opts.images.slice(0, need).filter(Boolean).length < need) return toast(need === 2 ? "首尾帧要放两张图" : "图生视频要先放一张图");
      if (showIntro) markTip("chat-intro");
      const conv = ensureConv(text || "视频");
      const label = opts.mode === "t2v" ? "" : opts.mode === "i2v" ? "（图生视频）" : "（首尾帧）";
      const imgs = opts.images.slice(0, need).filter((x): x is string => !!x);
      const user: ChatMsg = { id: uid(), role: "user", text: text || `让画面动起来${label}`, mode: "video", images: imgs.length ? imgs : undefined, createdAt: Date.now() };
      setInput("");
      setVideoOpts((o) => ({ ...o, images: [null, null] }));
      void runVideo(text, opts, conv, user);
    } else if (m === "image") {
      const picked = imageModel || firstModel(catalog, true, settings.defaultImageModel);
      if (!picked) return toast("还没有可用的生图模型，去渠道页启用一个吧", "err");
      if (showIntro) markTip("chat-intro");
      const conv = ensureConv(text);
      const opts = { ...imageOpts, refs: [...imageOpts.refs] };
      const user: ChatMsg = { id: uid(), role: "user", text, mode: "image", images: opts.refs.length ? opts.refs : undefined, createdAt: Date.now() };
      setInput("");
      setImageOpts((o) => ({ ...o, refs: [] }));
      enqueue({ id: uid(), kind: "image", conv, label: text, user, prompt: text, imageModel: picked, imageOpts: opts, system, temperature });
    } else {
      if (!chatModel) return toast(copy.chat.noModel, "err");
      if (showIntro) markTip("chat-intro");
      const conv = ensureConv(text);
      const user: ChatMsg = { id: uid(), role: "user", text, mode: "chat", images: attachments.length ? [...attachments] : undefined, createdAt: Date.now() };
      setInput("");
      setAttachments([]);
      enqueue({ id: uid(), kind: "chat", conv, label: text, user, models: [chatModel, ...compare], system, temperature });
    }
  }

  /**
   * 重新生成最后一轮回答：旧回答不删，标成旧分支折叠保留（以前是直接截断丢掉）。
   * 上一轮是并排回答时用同一组模型重来，否则只用当前模型。
   */
  function regenerate() {
    if (busyRef.current || queueRef.current.length) return;
    const list = msgsRef.current;
    let i = list.length - 1;
    while (i >= 0 && (list[i].role !== "user" || list[i].superseded)) i--;
    if (i < 0 || (list[i].mode && list[i].mode !== "chat")) return;
    const last = list.slice(i + 1).filter((m) => m.role === "assistant" && !m.superseded);
    const models: Picked[] =
      last.length > 1 && last[0].group ? last.map((m) => ({ model: m.model || "" })).filter((x) => x.model) : chatModel ? [chatModel] : [];
    if (!models.length) return toast(copy.chat.noModel, "err");
    const branchId = uid();
    enqueue({
      id: uid(),
      kind: "chat",
      conv: { id: convId, t: title },
      label: list[i].text,
      models,
      replaces: branchId,
      prepare: (l) => supersedeFrom(l, i + 1, branchId).list,
      system,
      temperature,
    });
  }

  function regenImage(m: ChatMsg) {
    if (!m.imageMeta || busyRef.current || queueRef.current.length) return;
    const picked = imageModel || firstModel(catalog, true, settings.defaultImageModel);
    if (!picked) return toast("还没有可用的生图模型，去渠道页启用一个吧", "err");
    const meta = m.imageMeta;
    enqueue({
      id: uid(),
      kind: "image",
      conv: { id: convId, t: title },
      label: meta.prompt,
      prompt: meta.prompt,
      imageModel: picked,
      imageOpts: { size: meta.size || "1024x1024", n: meta.n || 1, quality: (meta.quality as ImageOpts["quality"]) || "", refs: meta.refs || [] },
      system,
      temperature,
    });
  }

  // ===== 编辑重发 / 旧分支 =====
  /**
   * 编辑一条用户消息并重发：从这条起的现有内容标成旧分支（折叠保留、不进上下文、可恢复），
   * 编辑后的消息作为新分支起点追加在末尾重新生成。不截断、不丢数据，和现有线性消息数组最契合。
   */
  function editMessage(m: ChatMsg, text: string) {
    if (busyRef.current || queueRef.current.length) return toast("生成中不能编辑，等当前完成、队列清空后再试");
    const list = msgsRef.current;
    const i = list.findIndex((x) => x.id === m.id);
    if (i < 0 || m.superseded) return;
    const branchId = uid();
    const edited: ChatMsg = {
      id: uid(),
      role: "user",
      text,
      mode: m.mode || "chat",
      images: m.images?.length ? [...m.images] : undefined,
      edited: true,
      replaces: [branchId],
      createdAt: Date.now(),
    };
    const prepare = (l: ChatMsg[]) => [...supersedeFrom(l, i, branchId).list, edited];
    const conv = { id: convId, t: title };
    if (m.mode === "image") {
      const picked = imageModel || firstModel(catalog, true, settings.defaultImageModel);
      if (!picked) return toast("还没有可用的生图模型，去渠道页启用一个吧", "err");
      // 沿用原来那次生图的参数（尺寸 / 张数 / 质量），参考图就是这条消息带的图
      const prev = list.slice(i + 1).find((x) => x.role === "assistant" && !x.superseded)?.imageMeta;
      enqueue({
        id: uid(),
        kind: "image",
        conv,
        label: text,
        user: edited,
        prepare,
        prompt: text,
        imageModel: picked,
        imageOpts: { size: prev?.size || imageOpts.size, n: prev?.n || imageOpts.n, quality: (prev?.quality as ImageOpts["quality"]) || imageOpts.quality, refs: m.images || [] },
        replaces: branchId,
        system,
        temperature,
      });
    } else if (m.mode === "video") {
      // 沿用原来那次视频的参数；旧段先标好、编辑后的消息先落位，再提交新任务
      const prev = list.slice(i + 1).find((x) => x.role === "assistant" && !x.superseded)?.videoMeta;
      const opts: VideoOpts = prev
        ? {
            mode: prev.mode,
            service: prev.provider === "zhipu" ? "zhipu" : prev.space ? `hf:${prev.space}` : "",
            duration: prev.duration || 3,
            aspect: prev.aspect || "16:9",
            images: [prev.images?.[0] || null, prev.images?.[1] || null],
          }
        : { ...videoOpts, images: [...videoOpts.images] };
      updateMessages((l) => prepare(l));
      void runVideo(text, opts, conv);
    } else {
      if (!chatModel) return toast(copy.chat.noModel, "err");
      enqueue({ id: uid(), kind: "chat", conv, label: text, user: edited, prepare, models: [chatModel, ...compare], replaces: branchId, system, temperature });
    }
  }

  /** 恢复一个旧分支：它重新成为当前内容，现在这段则变成旧分支保留（可以再换回来） */
  function restoreBranch(branchId: string) {
    if (busyRef.current || queueRef.current.length) return toast("生成中不能切换分支，等当前完成、队列清空后再试");
    const list = msgsRef.current;
    const head = list.findIndex((m) => !m.superseded && m.replaces?.includes(branchId));
    if (head < 0) return toast("这个分支在内层，先恢复外层分支再换它");
    const nextBranch = uid();
    let restoredHead = false;
    const next = list.map((m, idx) => {
      if (m.branch === branchId && m.superseded) {
        const first = !restoredHead;
        restoredHead = true;
        // 恢复回来的起点记住「换回去」的分支，同时保留它原有的内层分叉指针
        return {
          ...m,
          superseded: false,
          branch: undefined,
          replaces: first ? [nextBranch, ...(m.replaces || []).filter((x) => x !== nextBranch)] : m.replaces,
        };
      }
      if (idx >= head && !m.superseded) return { ...m, superseded: true, branch: nextBranch };
      return m;
    });
    updateMessages(() => next);
    void save(next, convId, title);
  }

  function deleteBranch(branchId: string, count: number) {
    if (busyRef.current || queueRef.current.length) return;
    if (!confirm(`删除这个旧分支的 ${count} 条消息？删了就找不回来了。`)) return;
    const next = msgsRef.current
      .filter((m) => !(m.superseded && m.branch === branchId))
      .map((m) => (m.replaces?.includes(branchId) ? { ...m, replaces: m.replaces.filter((x) => x !== branchId) } : m));
    updateMessages(() => next);
    void save(next, convId, title);
  }

  function editImage(url: string) {
    setMode("image");
    setImageOpts((o) => ({ ...o, refs: [url] }));
    textRef.current?.focus();
  }

  async function healthCheck() {
    const list = channels.filter((c) => c.enabled);
    const push = (text: string) => updateMessages((l) => [...l, { id: uid(), role: "notice", text, createdAt: Date.now() }]);
    if (!list.length) return push(fill(copy.chat.healthNone, { name }));
    push(copy.chat.healthStart);
    const results = await Promise.all(
      list.map(async (c) => {
        try {
          const r = await api<{ ok: boolean; latencyMs?: number; message?: string }>(`/api/channels/${c.id}/test`, { body: {} });
          return { name: c.name, ...r };
        } catch (e) {
          return { name: c.name, ok: false, message: (e as Error).message };
        }
      }),
    );
    const ok = results.filter((r) => r.ok).length;
    const detail = results.map((r) => (r.ok ? `${r.name} ${r.latencyMs}ms` : `${r.name} 失败（${(r.message || "").slice(0, 60)}）`)).join("；");
    push(fill(copy.chat.healthDone, { ok, bad: results.length - ok, detail }));
    void app.refresh();
  }

  function suggestion(kind: string, prompt: string) {
    if (kind === "chat") {
      setMode("chat");
      setInput(prompt);
      textRef.current?.focus();
    } else if (kind === "image") {
      setMode("image");
      setInput(prompt);
      textRef.current?.focus();
    } else if (kind === "vision") {
      setMode("chat");
      const v = visionModel();
      if (v && !hasCap(chatModel, "vision")) setChatModel(v);
      setInput("帮我看看这张图里有什么");
      fileRef.current?.click();
    } else if (kind === "health") void healthCheck();
  }

  function hasCap(pk: Picked | undefined, cap: "vision") {
    if (!pk) return false;
    for (const g of catalog) {
      if (pk.channelId && g.channelId !== pk.channelId) continue;
      const m = g.models.find((x) => x.id === pk.model);
      if (m) return m.caps.includes(cap);
    }
    return false;
  }
  function visionModel(): Picked | undefined {
    for (const g of catalog) {
      if (g.disabled) continue;
      const m = g.models.find((x) => x.caps.includes("vision"));
      if (m) return { model: m.id, channelId: g.channelId };
    }
    return undefined;
  }
  // 附了图，但当前（或并排里的）模型没有「识图」标签
  const noVision = mode === "chat" && attachments.length > 0 ? [chatModel, ...compare].filter((x): x is Picked => !!x && !hasCap(x, "vision")) : [];
  const suggestVision = noVision.length ? visionModel() : undefined;
  const visionNotice = noVision.length ? (
    <div className="flex flex-wrap items-center gap-2 rounded-xl bg-warn/10 px-3 py-2 text-xs text-ink/80">
      <IdolAvatar size={18} />
      <span className="min-w-0 flex-1">
        {fill(copy.chat.noVision, { model: noVision.map((x) => x.model).join("、") })}
      </span>
      {suggestVision && !hasCap(chatModel, "vision") && (
        <button className="btn-ghost btn-sm" onClick={() => setChatModel(suggestVision)}>
          换成 {suggestVision.model}
        </button>
      )}
    </div>
  ) : null;

  // 并排回答：相邻、同组的回答合成一行；旧分支：相邻、同分支的折叠成一块
  type Row = ChatMsg | ChatMsg[] | { branchId: string; msgs: ChatMsg[] };
  const rows = useMemo<Row[]>(() => {
    const out: Row[] = [];
    // 同一旧分支可能被更早的内层旧分支隔开，按 branchId 合并成一块（放在它第一次出现的位置）
    const branchRows = new Map<string, { branchId: string; msgs: ChatMsg[] }>();
    for (const m of messages) {
      const last = out[out.length - 1];
      if (m.superseded && m.branch) {
        const row = branchRows.get(m.branch);
        if (row) row.msgs.push(m);
        else {
          const r = { branchId: m.branch, msgs: [m] };
          branchRows.set(m.branch, r);
          out.push(r);
        }
      } else if (m.role === "assistant" && m.group) {
        if (Array.isArray(last) && last[0].group === m.group) last.push(m);
        else out.push([m]);
      } else out.push(m);
    }
    return out;
  }, [messages]);

  const lastAssistantIdx = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) if (messages[i].role === "assistant" && !messages[i].superseded) return i;
    return -1;
  }, [messages]);

  /** 空闲且队列为空时才能编辑 / 切换分支（生成中改历史会和正在跑的那轮打架） */
  const idle = !streaming && !queue.length;

  const firstErrorId = useMemo(() => (seen("first-error") ? null : messages.find((m) => m.error && !m.pending && !m.superseded)?.id || null), [messages, seen]);

  if (notFound)
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 p-6 text-center">
        <IdolAvatar size={80} />
        <p className="text-sm text-muted">这个对话找不到了，可能已经被删除。</p>
        <Link href="/" className="btn-primary">
          开始新对话
        </Link>
      </div>
    );

  const ICONS: Record<string, typeof Code2> = { chat: Code2, image: Palette, vision: Eye, health: HeartPulse };

  return (
    <div className="flex h-full flex-col">
      {/* 顶栏 */}
      <header className="z-20 flex items-center gap-2 border-b border-rule bg-ground/85 px-3 py-2 backdrop-blur md:px-6">
        <button className="rounded-lg p-1.5 text-muted hover:bg-hover md:hidden" onClick={() => app.setSidebarOpen(true)} aria-label="打开菜单">
          <Menu size={20} />
        </button>
        <ModelPicker
          catalog={catalog}
          value={current}
          badge={showIntro ? <Num n={1} /> : undefined}
          onChange={(p, isImage) => {
            if (isImage) {
              setImageModel(p);
              setModeState("image");
            } else {
              setChatModel(p);
              setModeState("chat");
            }
          }}
        />
        <div className="ml-auto hidden truncate text-xs text-muted sm:block">{title}</div>
        {convId && messages.length > 0 && (
          <div className="relative ml-auto sm:ml-0">
            <button
              className="rounded-lg p-1.5 text-muted hover:bg-hover hover:text-ink disabled:opacity-40"
              title="导出对话"
              aria-label="导出对话"
              disabled={!idle}
              onClick={() => setExportOpen((v) => !v)}
            >
              <Download size={18} />
            </button>
            {exportOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => setExportOpen(false)} />
                <div className="card absolute right-0 top-full z-40 mt-1 w-44 p-1.5 shadow-2xl">
                  <div className="px-2 py-1 text-[11px] text-muted">导出这个对话</div>
                  {(
                    [
                      ["md", "Markdown（.md）"],
                      ["json", "JSON（.json）"],
                    ] as const
                  ).map(([f, l]) => (
                    <a
                      key={f}
                      href={`/api/conversations/${convId}/export?format=${f}`}
                      download
                      className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-soft"
                      onClick={() => setTimeout(() => setExportOpen(false), 0)}
                    >
                      <FileDown size={14} /> {l}
                    </a>
                  ))}
                </div>
              </>
            )}
          </div>
        )}
      </header>

      {/* 消息流 */}
      <div className="relative flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollRef}
        className="scroll-thin flex-1 overflow-y-auto"
        onScroll={(e) => {
          const el = e.currentTarget;
          const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
          stickRef.current = nearBottom;
          setShowJump(!nearBottom);
        }}
      >
        <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-6 md:px-6">
          {!loaded && (
            <div className="space-y-5 pt-2" aria-label="对话加载中" data-testid="chat-loading">
              {[72, 46, 60].map((w, i) => (
                <div key={i} className={`flex gap-3 ${i % 2 ? "flex-row-reverse" : ""}`}>
                  <div className="shimmer h-[30px] w-[30px] shrink-0 rounded-lg" />
                  <div className="shimmer h-16 rounded-2xl" style={{ width: `${w}%` }} />
                </div>
              ))}
            </div>
          )}
          {loaded && !messages.length && (
            <div className="pt-2 md:pt-6" data-testid="chat-empty">
              {ready && !hasModels ? (
                <RinneScene
                  mood="guide"
                  size="md"
                  ly={34}
                  priority
                  mobfull
                  testId="chat-empty-scene"
                  clip="guide-point"
                  replay={1400}
                  link={
                    <RinneBubble title={`我是${personaSelf(rinneOutfit)}，${name}的${personaRole(rinneOutfit)}。`}>
                      {fill(copy.chat.emptyNoChannel, { name })}
                    </RinneBubble>
                  }
                >
                  {/* 按钮放在气泡下方：手机上占满整行，不挤在气泡的窄栏里 */}
                  <Link href="/channels" className="btn-primary w-full sm:w-auto">
                    去接入线路
                  </Link>
                </RinneScene>
              ) : (
                <RinneScene
                  mood="welcome"
                  size="md"
                  ly={30}
                  priority
                  mobfull
                  testId="chat-empty-scene"
                  clip="login-wave"
                  replay={1400}
                  link={<RinneBubble>{rinneLine(rinneOutfit, "chat")}</RinneBubble>}
                >
                  <div className="flex w-full flex-col items-center">
                  {app.presets.length > 0 && (
                    <div className="mb-4 flex w-full max-w-2xl flex-wrap items-center justify-center gap-1.5" data-testid="preset-row">
                      <span className="mr-1 text-xs text-muted">{copy.chat.presetPick}</span>
                      {app.presets.slice(0, 8).map((ps) => (
                        <button
                          key={ps.id}
                          className={`chip ${system === ps.system ? "!border-acc !text-acc-ink" : ""}`}
                          onClick={() => applyPreset(ps)}
                          title={ps.system.slice(0, 120)}
                        >
                          <ScrollText size={12} /> {ps.name}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="grid w-full max-w-2xl grid-cols-2 gap-2.5">
                    {copy.suggestions.map((s) => {
                      const Icon = ICONS[s.kind];
                      return (
                        <button key={s.title} className="card flex items-start gap-2.5 p-3.5 text-left transition-colors hover:border-rule-strong hover:bg-hover/50" onClick={() => suggestion(s.kind, s.prompt)}>
                          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-soft text-acc-ink">
                            <Icon size={16} />
                          </span>
                          <span className="min-w-0">
                            <span className="block text-sm font-semibold">{s.title}</span>
                            <span className="line-clamp-1 text-xs text-muted">{s.prompt || (s.kind === "vision" ? "上传一张图让模型识别" : "挨个测速，看看哪条线路状态好")}</span>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                  </div>
                </RinneScene>
              )}
            </div>
          )}

          {rows.map((row) => {
            if (!Array.isArray(row) && "branchId" in row) {
              // 旧分支：默认折叠成一行，展开能看原文，恢复就换回当前内容，删除才真正丢掉
              const open = !!branchOpen[row.branchId];
              const canRestore = messages.some((m) => !m.superseded && m.replaces?.includes(row.branchId));
              return (
                <div key={row.branchId} className="rounded-2xl border border-dashed border-rule px-3 py-2" data-testid="old-branch">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                    <GitBranch size={13} className="shrink-0" />
                    <span className="font-medium text-ink/70">旧分支 · {row.msgs.length} 条</span>
                    <span className="hidden sm:inline">编辑重发 / 重新生成前的内容，不进入上下文</span>
                    <span className="ml-auto flex items-center gap-1">
                      <button
                        className="btn-ghost btn-sm"
                        aria-expanded={open}
                        onClick={() => setBranchOpen((o) => ({ ...o, [row.branchId]: !open }))}
                      >
                        {open ? "收起" : "展开"} <ChevronDown size={12} className={open ? "rotate-180" : ""} />
                      </button>
                      <button
                        className="btn-ghost btn-sm"
                        disabled={!idle || !canRestore}
                        title={!idle ? "生成中不能切换分支" : canRestore ? "把这段换回当前内容，现在这段变成旧分支保留" : "这个分支在内层，先恢复外层分支再换它"}
                        onClick={() => restoreBranch(row.branchId)}
                      >
                        <RotateCcw size={12} /> 恢复
                      </button>
                      <button
                        className="rounded-lg p-1.5 text-muted hover:bg-hover hover:text-bad disabled:opacity-40"
                        disabled={!idle}
                        title="删除这个旧分支"
                        aria-label="删除这个旧分支"
                        onClick={() => deleteBranch(row.branchId, row.msgs.length)}
                      >
                        <Trash2 size={14} />
                      </button>
                    </span>
                  </div>
                  {open && (
                    <div className="mt-3 flex flex-col gap-6 opacity-60">
                      {row.msgs.map((m) => (
                        <MessageItem key={m.id} m={m} isLast={false} streaming={false} />
                      ))}
                    </div>
                  )}
                </div>
              );
            }
            if (Array.isArray(row)) {
              const isLastGroup = row.some((m) => messages.indexOf(m) === lastAssistantIdx);
              return (
                <div key={row[0].group} className="-mx-1 overflow-x-auto pb-1" data-testid="compare-row">
                  <div className="grid gap-3 px-1" style={{ gridTemplateColumns: `repeat(${row.length}, minmax(250px, 1fr))` }}>
                    {row.map((m) => (
                      <div key={m.id} className={`card min-w-0 p-3 transition ${m.alt ? "opacity-80" : "ring-2 ring-acc/50"}`}>
                        <div className="mb-2 flex items-center justify-end gap-2">
                          {m.alt ? (
                            <button className="btn-ghost btn-sm" disabled={!idle || m.pending} onClick={() => choose(m.group!, m.id)}>
                              选用这个
                            </button>
                          ) : (
                            <span className="pill !m-0 !py-0.5 text-[11px]">
                              <Check size={12} /> 已选用
                            </span>
                          )}
                        </div>
                        <MessageItem
                          m={m}
                          isLast={isLastGroup && !m.alt}
                          streaming={streaming}
                          onRegenerate={idle ? regenerate : undefined}
                          firstErrorTip={m.id === firstErrorId}
                          onFirstErrorSeen={() => markTip("first-error")}
                        />
                      </div>
                    ))}
                  </div>
                  {isLastGroup && idle && <p className="mt-1.5 px-1 text-[11px] text-muted">{copy.chat.compareHint}</p>}
                </div>
              );
            }
            const m = row;
            const i = messages.indexOf(m);
            // 这条后面的第一条有效回答还在生成（视频任务）：先别编辑，免得和任务状态打架
            const nextAssistant = m.role === "user" ? messages.slice(i + 1).find((x) => x.role === "assistant" && !x.superseded) : undefined;
            const activeAfter = m.role === "user" ? messages.slice(i).filter((x) => !x.superseded).length : 0;
            return (
              <MessageItem
                key={m.id}
                m={m}
                isLast={i === lastAssistantIdx}
                streaming={streaming}
                onRegenerate={idle ? regenerate : undefined}
                onEditImage={editImage}
                onAnimateImage={animateImage}
                onRegenImage={idle ? () => regenImage(m) : undefined}
                onRegenVideo={() => regenVideo(m)}
                onEdit={m.role === "user" && idle && !nextAssistant?.pending ? (text) => editMessage(m, text) : undefined}
                editHint={activeAfter > 1 ? `这条和后面的 ${activeAfter - 1} 条会保留为旧分支，不进入上下文，可恢复。` : "原消息会保留为旧分支，可恢复。"}
                firstErrorTip={m.id === firstErrorId}
                onFirstErrorSeen={() => markTip("first-error")}
                promptDone={
                  m.role === "user" &&
                  (m.mode === "image" || m.mode === "video") &&
                  !messages[i + 1]?.superseded &&
                  !!(messages[i + 1]?.images?.length || messages[i + 1]?.video)
                }
              />
            );
          })}

          {firstImageTip && (
            <Coach
              onOk={() => {
                setFirstImageTip(false);
                markTip("first-image");
              }}
            >
              {copy.chat.firstImageTip}
            </Coach>
          )}
        </div>
      </div>
      {showJump && messages.length > 0 && (
        <button
          className="absolute bottom-3 right-4 z-10 flex h-9 w-9 items-center justify-center rounded-full border border-rule bg-card text-muted shadow-lg transition hover:text-ink md:right-8"
          aria-label="回到底部"
          title="回到底部"
          onClick={() => {
            const el = scrollRef.current;
            if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
            stickRef.current = true;
            setShowJump(false);
          }}
        >
          <ArrowDown size={16} />
        </button>
      )}
      </div>

      {/* 输入区 */}
      <div className="mx-auto w-full max-w-3xl px-3 pb-3 md:px-6 md:pb-5">
        {showIntro && (
          <div className="mb-2">
            <Coach onOk={() => markTip("chat-intro")}>
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                <span>
                  <b>①</b> 点顶部换模型
                </span>
                <span>
                  <b>②</b> 用这个开关切到生图
                </span>
                <span>
                  <b>③</b> 输入 <code className="rounded bg-white/15 px-1">/图 描述</code> 快速生图
                </span>
              </div>
            </Coach>
          </div>
        )}
        {queue.length > 0 && (
          <div className="mb-2 rounded-2xl border border-rule bg-card px-3 py-2 shadow-sm" data-testid="send-queue" aria-live="polite">
            <div className="flex items-center gap-1.5 text-xs text-muted">
              <Clock3 size={13} className="shrink-0" />
              <span className="font-medium text-ink/70">排队中 {queue.length} 条</span>
              <span className="hidden sm:inline">当前生成完依次发送</span>
              <button className="ml-auto shrink-0 font-medium text-muted hover:text-bad" onClick={() => updateQueue([])}>
                清空队列
              </button>
            </div>
            <ul className="mt-1.5 flex flex-col gap-1">
              {queue.map((job, idx) => (
                <li key={job.id} className="flex items-center gap-2 rounded-lg bg-soft px-2 py-1.5 text-[13px]">
                  <span className="shrink-0 rounded bg-card px-1.5 py-px text-[11px] text-muted">
                    {idx + 1} · {job.kind === "image" ? "生图" : "对话"}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{job.label}</span>
                  {!!job.user?.images?.length && <span className="shrink-0 text-[11px] text-muted">{job.user.images.length} 张图</span>}
                  <button
                    className="shrink-0 rounded-md p-1 text-muted hover:bg-hover hover:text-ink"
                    title="取回输入框修改"
                    aria-label="取回修改"
                    onClick={() => pullBack(job)}
                  >
                    <PencilLine size={13} />
                  </button>
                  <button
                    className="shrink-0 rounded-md p-1 text-muted hover:bg-hover hover:text-bad"
                    title="取消这条"
                    aria-label="取消排队"
                    data-testid="queue-cancel"
                    onClick={() => cancelQueued(job.id)}
                  >
                    <X size={14} />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="relative">
        <RinnePeek input={input} busy={streaming} />
        <Composer
          mode={mode}
          setMode={setMode}
          videoOpts={videoOpts}
          setVideoOpts={setVideoOpts}
          videoCfg={videoCfg}
          input={input}
          setInput={setInput}
          attachments={attachments}
          setAttachments={setAttachments}
          imageOpts={imageOpts}
          setImageOpts={setImageOpts}
          system={system}
          setSystem={setSystem}
          temperature={temperature}
          setTemperature={setTemperature}
          streaming={streaming}
          disabled={!loaded}
          onSend={() => send()}
          onStop={() => abortRef.current?.abort()}
          showNums={showIntro}
          fileInputRef={fileRef}
          textRef={textRef}
          presets={app.presets}
          onApplyPreset={applyPreset}
          catalog={catalog}
          primary={chatModel}
          compare={compare}
          setCompare={setCompare}
          visionNotice={visionNotice}
        />
        </div>
        <p className="mt-1.5 hidden text-center text-[11px] text-muted sm:block">{copy.chat.hint}</p>
      </div>
    </div>
  );
}
