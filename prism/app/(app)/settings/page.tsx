"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Laptop, Loader2, LogOut, Moon, RotateCcw, Sun } from "lucide-react";
import { useApp, type Theme } from "@/components/AppContext";
import { PageHeader, Toggle, toast } from "@/components/ui";
import { api } from "@/lib/client/api";
import { PERSONA_SYSTEM_PROMPT, callName, copy, fill, personaName, personaRole, personaSelf } from "@/lib/copy";
import { useRinne } from "@/components/rinne/RinneProvider";
import type { Settings } from "@/lib/types";
import { RinnePageHead } from "@/components/rinne/RinnePageHead";

import dynamic from "next/dynamic";

// 预设和备份按需加载
const PresetManager = dynamic(() => import("@/components/PresetManager"), { ssr: false, loading: () => <div className="shimmer h-16 rounded-xl" /> });
const BackupPanel = dynamic(() => import("@/components/BackupPanel"), { ssr: false, loading: () => <div className="shimmer h-24 rounded-xl" /> });
const Wardrobe = dynamic(() => import("@/components/rinne/Wardrobe").then((m) => m.Wardrobe), { ssr: false, loading: () => <div className="shimmer h-64 rounded-xl" /> });
const VideoPanel = dynamic(() => import("@/components/VideoPanel"), { ssr: false, loading: () => <div className="shimmer h-40 rounded-xl" /> });
const IconSettings = dynamic(() => import("@/components/IconSettings"), { ssr: false, loading: () => <div className="shimmer h-40 rounded-lg" /> });
const DbPanel = dynamic(() => import("@/components/DbPanel").then((m) => m.DbPanel), { ssr: false, loading: () => <div className="shimmer h-24 rounded-xl" /> });

function Section({ title, sub, children, id }: { title: string; sub?: string; children: React.ReactNode; id?: string }) {
  return (
    <section className="card scroll-mt-[116px] p-4 sm:p-5" id={id}>
      <h2 className="text-[15px] font-semibold tracking-tight">{title}</h2>
      {sub && <p className="mt-1 text-xs leading-relaxed text-muted">{sub}</p>}
      <div className="mt-4">{children}</div>
    </section>
  );
}


/** 设置页分组导航：分组标签 + 分区锚点，吸顶在页头下；滚动时高亮当前分区，深链（#backup 等）进来直接落到对应分区 */
const NAV: { g: string; items: { id: string; t: string }[] }[] = [
  { g: "形象", items: [{ id: "call", t: "称呼" }, { id: "wardrobe", t: "衣柜" }, { id: "persona", t: "口吻" }] },
  { g: "对话", items: [{ id: "defaults", t: "默认" }, { id: "presets", t: "预设" }] },
  { g: "服务与外观", items: [{ id: "video", t: "视频" }, { id: "appearance", t: "外观" }] },
  { g: "数据", items: [{ id: "account", t: "密码" }, { id: "storage", t: "存储" }, { id: "backup", t: "备份" }, { id: "other", t: "其他" }] },
];

function SettingsNav({ rootRef }: { rootRef: React.RefObject<HTMLDivElement | null> }) {
  const [active, setActive] = useState("call");
  const barRef = useRef<HTMLDivElement>(null);
  const lockRef = useRef(0);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const ids = NAV.flatMap((g) => g.items.map((i) => i.id));
    const els = ids.map((id) => document.getElementById(id)).filter((e): e is HTMLElement => !!e);
    const io = new IntersectionObserver(
      (es) => {
        if (Date.now() < lockRef.current) return;
        for (const e of es) if (e.isIntersecting) setActive(e.target.id);
      },
      { root, rootMargin: "-130px 0px -65% 0px" },
    );
    els.forEach((e) => io.observe(e));
    // 深链进来（/settings#db、#video 等旧锚点也在分区内）：动态面板（备份/衣柜等）加载后会把页面撑高，
    // 只在 60ms 滚一次会落在目标分区上方一截（实测 #backup 落在「存储」处）。补滚几次直到落位，
    // 用户自己一滚动就停手，不抢方向盘。
    const hash = decodeURIComponent(window.location.hash.slice(1));
    if (hash && document.getElementById(hash)) {
      if (ids.includes(hash)) setActive(hash);
      let stopped = false;
      const stop = () => { stopped = true; };
      root.addEventListener("wheel", stop, { passive: true, once: true });
      root.addEventListener("touchstart", stop, { passive: true, once: true });
      const timers = [60, 350, 900].map((ms) =>
        setTimeout(() => {
          if (stopped) return;
          const el = document.getElementById(hash);
          // 已经贴在吸顶导航下方（scroll-mt 116）就不用再滚
          if (el && Math.abs(el.getBoundingClientRect().top - 116) > 24) el.scrollIntoView({ block: "start" });
        }, ms),
      );
      return () => {
        timers.forEach(clearTimeout);
        root.removeEventListener("wheel", stop);
        root.removeEventListener("touchstart", stop);
        io.disconnect();
      };
    }
    return () => io.disconnect();
  }, [rootRef]);

  useEffect(() => {
    const bar = barRef.current;
    const chip = bar?.querySelector<HTMLElement>(`[data-nav="${active}"]`);
    if (!bar || !chip) return;
    bar.scrollTo({ left: chip.offsetLeft - bar.clientWidth / 2 + chip.clientWidth / 2, behavior: "smooth" });
  }, [active]);

  const go = (id: string) => {
    lockRef.current = Date.now() + 700;
    setActive(id);
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
    window.history.replaceState(null, "", `#${id}`);
  };

  return (
    <nav aria-label="设置分区" className="sticky top-14 z-10 border-b border-rule bg-ground/90 backdrop-blur-md">
      <div ref={barRef} className="scroll-thin scroll-fade-x flex items-center gap-1 overflow-x-auto px-3 py-2 pr-8 sm:px-4 md:px-8">
        {NAV.map((g, gi) => (
          <span key={g.g} className="flex shrink-0 items-center gap-1">
            {gi > 0 && <span className="mx-1 h-4 w-px bg-rule" aria-hidden />}
            <span className="px-0.5 text-[11px] text-muted">{g.g}</span>
            {g.items.map((i) => (
              <button
                key={i.id}
                data-nav={i.id}
                aria-current={active === i.id ? "true" : undefined}
                className={`chip shrink-0 px-2.5 py-1 text-[13px] ${active === i.id ? "chip-on font-medium" : ""}`}
                onClick={() => go(i.id)}
              >
                {i.t}
              </button>
            ))}
          </span>
        ))}
      </div>
    </nav>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const { settings, updateSettings, theme, setTheme, flags, name } = useApp();
  const { outfit } = useRinne();
  const persona = personaName(outfit);
  const role = personaRole(outfit);
  const [custom, setCustom] = useState(settings.customName);
  const [system, setSystem] = useState(settings.defaultSystem);
  const [temp, setTemp] = useState(settings.temperature);
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [showPrompt, setShowPrompt] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setCustom(settings.customName);
    setSystem(settings.defaultSystem);
    setTemp(settings.temperature);
  }, [settings.customName, settings.defaultSystem, settings.temperature]);

  async function save(p: Partial<Settings>, msg = "已保存") {
    try {
      await updateSettings(p);
      toast(msg, "ok");
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  async function replay() {
    setBusy("replay");
    try {
      await api("/api/onboarding", { method: "PUT", body: { reset: true } });
      router.push("/onboarding");
    } catch (e) {
      toast((e as Error).message, "err");
      setBusy(null);
    }
  }

  async function changePw() {
    if (pw.trim().length < 6) return toast("密码至少 6 位", "err");
    setBusy("pw");
    try {
      await api("/api/auth/setup", { body: { password: pw } });
      setPw("");
      toast("访问密码已更新", "ok");
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(null);
    }
  }

  async function logout() {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    window.location.href = "/login";
  }

  const modes: { v: Settings["callMode"]; t: string }[] = [
    { v: "you", t: "你" },
    { v: "producer", t: "制作人" },
    { v: "custom", t: "自定义" },
  ];
  const themes: { v: Theme; t: string; icon: React.ReactNode }[] = [
    { v: "system", t: "跟随系统", icon: <Laptop size={14} /> },
    { v: "light", t: "浅色", icon: <Sun size={14} /> },
    { v: "dark", t: "深色", icon: <Moon size={14} /> },
  ];

  return (
    <div ref={scrollRef} className="scroll-thin h-full overflow-y-auto">
      <PageHeader title="设置" />
      <SettingsNav rootRef={scrollRef} />
      <div className="mx-auto max-w-2xl space-y-3 px-3 py-5 sm:space-y-4 sm:px-4 sm:py-6 md:px-8">
        <RinnePageHead page="settings">{fill(copy.persona.hello, { name, persona: personaSelf(outfit) })}</RinnePageHead>

        <Section id="call" title={`${persona}怎么称呼你`} sub={`界面台词和「让模型也用${persona}的口吻」都会用这个称呼`}>
          <div className="flex flex-wrap gap-2">
            {modes.map((m) => (
              <button
                key={m.v}
                aria-pressed={settings.callMode === m.v}
                className={`chip px-3 py-1.5 text-sm ${settings.callMode === m.v ? "chip-on" : ""}`}
                onClick={() => save({ callMode: m.v }, "称呼已更新")}
              >
                {m.t}
              </button>
            ))}
          </div>
          {settings.callMode === "custom" && (
            <div className="mt-3 flex gap-2">
              <input
                className="input"
                maxLength={20}
                placeholder="想被怎么叫？最多 20 个字"
                aria-label="自定义称呼"
                value={custom}
                onChange={(e) => setCustom(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && custom.trim() !== settings.customName) void save({ customName: custom.trim() }, "称呼已更新");
                }}
              />
              <button className="btn-primary shrink-0" onClick={() => save({ customName: custom.trim() }, "称呼已更新")} disabled={custom.trim() === settings.customName}>
                保存
              </button>
            </div>
          )}
          <p className="mt-3 text-xs text-muted">
            预览：“{fill(copy.persona.tagline, { name: callName(settings.callMode, custom.trim() || settings.customName), role })}”
          </p>
        </Section>

        <Section id="wardrobe" title="形象 / 衣柜" sub="十套形象，选好后所有页面都会换上，换设备也一样">
          <Wardrobe />
        </Section>

        <Section id="persona" title={`让模型也用${persona}的口吻`} sub={`打开后，聊天页的回答会以${persona}的身份说话。只影响聊天页，不影响对外接口。`}>
          <div className="flex items-center gap-3">
            <Toggle on={settings.personaInModel} label={`让模型也用${persona}的口吻`} onChange={(v) => save({ personaInModel: v }, v ? "已开启，接下来由我来回答。" : "已关闭")} />
            <span className="text-sm">{settings.personaInModel ? "已开启" : "已关闭"}</span>
            <button className="ml-auto text-xs text-muted hover:text-ink" onClick={() => setShowPrompt((v) => !v)}>
              {showPrompt ? "收起人设提示词" : "查看人设提示词"}
            </button>
          </div>
          {showPrompt && (
            <pre className="mt-3 whitespace-pre-wrap rounded-xl bg-soft p-3 font-mono text-xs leading-relaxed text-muted">{fill(PERSONA_SYSTEM_PROMPT, { name, persona, role })}</pre>
          )}
        </Section>

        <Section id="defaults" title="默认系统提示词与温度" sub="只用在聊天页的新对话">
          <textarea
            className="input min-h-24 resize-y"
            placeholder="例如：回答尽量简洁，用中文。"
            value={system}
            onChange={(e) => setSystem(e.target.value)}
          />
          <div className="mt-3 flex items-center gap-3">
            <span className="shrink-0 text-sm">温度</span>
            <input type="range" min={0} max={2} step={0.1} value={temp} onChange={(e) => setTemp(Number(e.target.value))} className="w-full accent-[var(--acc)]" />
            <span className="w-8 shrink-0 text-right font-mono text-sm">{temp.toFixed(1)}</span>
          </div>
          <div className="mt-3 flex justify-end">
            <button
              className="btn-primary btn-sm"
              onClick={() => save({ defaultSystem: system, temperature: temp })}
              disabled={system === settings.defaultSystem && temp === settings.temperature}
            >
              保存
            </button>
          </div>
        </Section>

        <Section id="presets" title="提示词预设" sub="常用的系统提示词存成预设，新建对话时在空白页或「系统提示词」里点一下就能套用">
          <PresetManager />
        </Section>

        <Section id="video" title="视频服务" sub="Hugging Face（MCP 调用 ZeroGPU Space）和智谱 CogVideoX-Flash，都有免费额度。在这里添加 Key、测试连接、选默认服务和 Space">
          <VideoPanel />
        </Section>

        <Section id="appearance" title="外观">
          <div className="label">主题</div>
          <div className="flex flex-wrap gap-2">
            {themes.map((t) => (
              <button key={t.v} aria-pressed={theme === t.v} className={`chip px-3 py-1.5 text-sm ${theme === t.v ? "chip-on" : ""}`} onClick={() => setTheme(t.v)}>
                {t.icon} {t.t}
              </button>
            ))}
          </div>
          <div id="icon" className="mt-5 scroll-mt-[116px] border-t border-rule pt-4">
            <div className="label">图标</div>
            <p className="mb-3 text-xs leading-relaxed text-muted">浏览器标签页和安卓主屏幕上的站点图标，可以选内置的，也可以上传自己的</p>
            <IconSettings />
          </div>
        </Section>

        <Section id="account" title="访问密码">
          {flags.envPassword ? (
            <p className="text-sm text-muted">密码由环境变量 ACCESS_PASSWORD 管理，要改的话请到 Vercel 的环境变量里修改并重新部署。</p>
          ) : (
            <div className="flex gap-2">
              <input
                className="input"
                type="password"
                autoComplete="new-password"
                placeholder="新密码，至少 6 位"
                aria-label="新访问密码"
                value={pw}
                disabled={busy === "pw"}
                onChange={(e) => setPw(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && pw && busy !== "pw") void changePw();
                }}
              />
              <button className="btn-primary shrink-0" onClick={changePw} disabled={!pw || busy === "pw"}>
                {busy === "pw" && <Loader2 size={14} className="animate-spin" />} 修改
              </button>
            </div>
          )}
        </Section>

        <Section id="storage" title="存储与容量">
          <ul className="space-y-1.5 text-sm">
            <li>
              <span className="text-muted">数据：</span>
              {flags.storage === "postgres" ? "PostgreSQL 数据库" : "本地文件 .data/kv.json（仅适合本地开发）"}
            </li>
            <li>
              <span className="text-muted">图片：</span>
              {flags.blob
                ? "Vercel Blob"
                : flags.storage === "postgres"
                  ? "压缩后存在 PostgreSQL 里，超过总量上限会自动删掉最早的图（接上 Vercel Blob 就没有这个限制）"
                  : "存在本地文件里"}
            </li>
          </ul>
          <div id="db" className="mt-5 scroll-mt-[116px] border-t border-rule pt-4">
            <div className="label">数据库容量</div>
            <p className="mb-3 text-xs leading-relaxed text-muted">额度按 DB_QUOTA_MB 计算（默认 1GB）。打开这一页时量一次，可以按类型和时间清理旧数据</p>
            <DbPanel />
          </div>
        </Section>

        <Section id="backup" title="备份与恢复" sub="加密备份、完整备份、服务端自动备份都在这里">
          <BackupPanel />
        </Section>

        <Section id="other" title="其他">
          <div className="flex flex-wrap gap-2">
            <button className="btn-ghost" onClick={replay} disabled={busy === "replay"}>
              {busy === "replay" ? <Loader2 size={14} className="animate-spin" /> : <RotateCcw size={14} />} 重新看引导
            </button>
            <button className="btn-danger" onClick={logout}>
              <LogOut size={14} /> 退出登录
            </button>
          </div>
          <p className="mt-2 text-xs text-muted">重新看引导不会删掉已有的渠道，聊天页的提示也会重新出现。</p>
        </Section>
      </div>
    </div>
  );
}
