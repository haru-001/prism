import type { Mood } from "@/lib/rinne";

/**
 * 棱音动作（v4）：不再播放由单张立绘形变生成的短视频。
 * 旧做法把头和脚钉住、只拉动中间的躯干，人物会像橡皮一样弯折，脖子错位、腿发弯，看着抖动变形；
 * 现在改成整张立绘做刚体动作（CSS：呼吸、轻摆、小跳、点头式下沉），人物永远不变形，
 * 也不用再下载任何视频（省掉约 38MB 素材）。动作定义在 rinne.css 的「棱音动作」一节，按状态选。
 *
 * ClipId 仍保留，作为「这个场景想要的动作」的名字，调用处不用改。
 */
export type ClipId = "idle-blink" | "login-wave" | "image-done" | "guide-point" | "think-loop" | "error-sorry" | "imaging-work";
export const CLIP_MOOD: Record<ClipId, Mood> = {
  "idle-blink": "waiting",
  "login-wave": "welcome",
  "image-done": "success",
  "guide-point": "guide",
  "think-loop": "thinking",
  "error-sorry": "error",
  "imaging-work": "imaging",
};
/** 状态 → 默认动作 */
export const MOOD_CLIP: Partial<Record<Mood, ClipId>> = Object.fromEntries(Object.entries(CLIP_MOOD).map(([c, m]) => [m, c])) as Partial<Record<Mood, ClipId>>;
