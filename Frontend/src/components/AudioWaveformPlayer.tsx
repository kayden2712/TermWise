import type React from "react";
import { useEffect, useState } from "react";
import { Download, Pause, Play, RotateCcw, RotateCw } from "lucide-react";
import type { DownloadFormat } from "../api/types";

export interface AudioWaveformPlayerProps {
  audioRef: React.RefObject<HTMLAudioElement | null>;
  audioUrl: string;
  sessionId: string;
  duration: number;
  currentTime: number;
  onTimeUpdate: (time: number) => void;
  onSeek: (time: number) => void;
  getDownloadUrl: (sessionId: string, format: DownloadFormat) => string;
  files?: DownloadFormat[];
}

const PLAYBACK_RATES = [0.75, 1, 1.25, 1.5] as const;

const CHANNEL_1_BARS: ReadonlyArray<{ x: number; y: number; h: number }> = [
  { x: 12, y: 14, h: 24 },
  { x: 20, y: 6, h: 40 },
  { x: 28, y: 10, h: 32 },
  { x: 36, y: 18, h: 16 },
  { x: 60, y: 16, h: 20 },
  { x: 68, y: 8, h: 36 },
  { x: 76, y: 14, h: 24 },
  { x: 110, y: 12, h: 28 },
  { x: 118, y: 4, h: 44 },
  { x: 126, y: 10, h: 32 },
  { x: 134, y: 18, h: 16 },
  { x: 180, y: 15, h: 22 },
  { x: 188, y: 7, h: 38 },
  { x: 196, y: 12, h: 28 },
  { x: 240, y: 10, h: 32 },
  { x: 248, y: 3, h: 46 },
  { x: 256, y: 8, h: 36 },
  { x: 264, y: 14, h: 24 },
  { x: 310, y: 18, h: 16 },
  { x: 318, y: 10, h: 32 },
  { x: 360, y: 6, h: 40 },
  { x: 368, y: 12, h: 28 },
  { x: 376, y: 16, h: 20 },
  { x: 430, y: 14, h: 24 },
  { x: 438, y: 6, h: 40 },
  { x: 446, y: 12, h: 28 },
  { x: 510, y: 8, h: 36 },
  { x: 518, y: 4, h: 44 },
  { x: 526, y: 12, h: 28 },
  { x: 590, y: 14, h: 24 },
  { x: 598, y: 8, h: 36 },
  { x: 650, y: 10, h: 32 },
  { x: 658, y: 5, h: 42 },
  { x: 666, y: 12, h: 28 },
  { x: 740, y: 14, h: 24 },
  { x: 748, y: 6, h: 40 },
  { x: 756, y: 10, h: 32 },
  { x: 820, y: 8, h: 36 },
  { x: 828, y: 14, h: 24 },
  { x: 890, y: 10, h: 32 },
  { x: 898, y: 6, h: 40 },
  { x: 940, y: 14, h: 24 },
  { x: 948, y: 18, h: 16 },
];

const CHANNEL_2_BARS: ReadonlyArray<{ x: number; y: number; h: number }> = [
  { x: 44, y: 62, h: 20 },
  { x: 52, y: 56, h: 32 },
  { x: 90, y: 60, h: 24 },
  { x: 98, y: 54, h: 36 },
  { x: 150, y: 64, h: 16 },
  { x: 158, y: 58, h: 28 },
  { x: 210, y: 56, h: 32 },
  { x: 218, y: 62, h: 20 },
  { x: 280, y: 58, h: 28 },
  { x: 288, y: 54, h: 36 },
  { x: 296, y: 62, h: 20 },
  { x: 336, y: 60, h: 24 },
  { x: 344, y: 56, h: 32 },
  { x: 400, y: 64, h: 16 },
  { x: 408, y: 58, h: 28 },
  { x: 470, y: 54, h: 36 },
  { x: 478, y: 60, h: 24 },
  { x: 550, y: 62, h: 20 },
  { x: 558, y: 56, h: 32 },
  { x: 620, y: 58, h: 28 },
  { x: 628, y: 64, h: 16 },
  { x: 700, y: 54, h: 36 },
  { x: 708, y: 60, h: 24 },
  { x: 780, y: 62, h: 20 },
  { x: 788, y: 56, h: 32 },
  { x: 850, y: 58, h: 28 },
  { x: 858, y: 64, h: 16 },
  { x: 918, y: 60, h: 24 },
  { x: 926, y: 56, h: 32 },
];

export function formatAudioTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return "00:00";
  }
  const totalSeconds = Math.floor(seconds);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");
  if (hours > 0) {
    return `${String(hours).padStart(2, "0")}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

function formatRateLabel(rate: number): string {
  if (rate === 1) return "1.0x";
  if (rate === 1.5) return "1.5x";
  return `${rate}x`;
}

export function AudioWaveformPlayer({
  audioRef,
  audioUrl,
  sessionId,
  duration,
  currentTime,
  onTimeUpdate,
  onSeek,
  getDownloadUrl,
  files = ["srt", "vtt", "txt", "docx"],
}: AudioWaveformPlayerProps) {
  const [isPlaying, setIsPlaying] = useState(false);
  const [mediaDuration, setMediaDuration] = useState<number>(duration);
  const [rateIndex, setRateIndex] = useState<number>(1); // 1.0x default

  useEffect(() => {
    setMediaDuration(duration);
  }, [duration]);

  const effectiveDuration =
    Number.isFinite(mediaDuration) && mediaDuration > 0
      ? mediaDuration
      : Number.isFinite(duration) && duration > 0
        ? duration
        : 0;

  const playheadX =
    effectiveDuration > 0
      ? Math.min(1000, Math.max(0, (currentTime / effectiveDuration) * 1000))
      : 0;

  const currentRate = PLAYBACK_RATES[rateIndex];

  const handleTogglePlay = () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (isPlaying || !audio.paused) {
      audio.pause();
      setIsPlaying(false);
    } else {
      try {
        const result = audio.play();
        if (result && typeof result.catch === "function") {
          result.catch(() => {
            setIsPlaying(false);
          });
        }
        setIsPlaying(true);
      } catch {
        setIsPlaying(false);
      }
    }
  };

  const handleCycleRate = () => {
    const nextIdx = (rateIndex + 1) % PLAYBACK_RATES.length;
    const nextRate = PLAYBACK_RATES[nextIdx];
    setRateIndex(nextIdx);
    if (audioRef.current) {
      audioRef.current.playbackRate = nextRate;
    }
  };

  const handleWaveformClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (effectiveDuration <= 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
    onSeek(ratio * effectiveDuration);
  };

  const handleWaveformKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (effectiveDuration <= 0) return;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      onSeek(Math.max(0, currentTime - 5));
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      onSeek(Math.min(effectiveDuration, currentTime + 5));
    }
  };

  const timeTicks = [0, 0.2, 0.4, 0.6, 0.8, 1].map((fraction) =>
    formatAudioTime(fraction * effectiveDuration)
  );

  return (
    <div className="flex flex-col gap-4">
      <audio
        ref={audioRef}
        src={audioUrl}
        preload="metadata"
        onTimeUpdate={(e) => onTimeUpdate(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration;
          if (Number.isFinite(d) && d > 0) {
            setMediaDuration(d);
          }
        }}
        onPlay={() => setIsPlaying(true)}
        onPause={() => setIsPlaying(false)}
        onEnded={() => setIsPlaying(false)}
      />

      {/* Dual-Channel Waveform Visualization */}
      <div className="flex flex-col gap-2 rounded-lg border border-card-border bg-surface px-4 py-4">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-on-surface-variant">
            Bản ghi âm thanh
          </span>
          <div className="flex items-center gap-1 font-mono text-xs tabular-nums">
            <span className="text-on-surface">{formatAudioTime(currentTime)}</span>
            <span className="text-on-surface-variant">/</span>
            <span className="text-on-surface-variant">
              {formatAudioTime(effectiveDuration)}
            </span>
          </div>
        </div>

        <div
          role="slider"
          tabIndex={0}
          aria-label="Thanh tua sóng âm thanh"
          aria-valuemin={0}
          aria-valuemax={Math.round(effectiveDuration)}
          aria-valuenow={Math.round(currentTime)}
          aria-valuetext={`${formatAudioTime(currentTime)} trên ${formatAudioTime(effectiveDuration)}`}
          onClick={handleWaveformClick}
          onKeyDown={handleWaveformKeyDown}
          className="w-full cursor-pointer overflow-hidden rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <svg
            viewBox="0 0 1000 96"
            className="h-24 w-full select-none"
            role="img"
            aria-label="Biểu đồ sóng âm thanh hai kênh"
          >
            {/* Channel 1: Warm Amber */}
            <line x1="0" y1="26" x2="1000" y2="26" stroke="var(--color-card-border)" strokeWidth="1" />
            <g fill="var(--color-primary)">
              {CHANNEL_1_BARS.map((bar) => (
                <rect
                  key={`c1-${bar.x}`}
                  x={bar.x}
                  y={bar.y}
                  width="3"
                  height={bar.h}
                  rx="1.5"
                />
              ))}
            </g>

            {/* Channel 2: Cool Slate Blue */}
            <line x1="0" y1="72" x2="1000" y2="72" stroke="var(--color-card-border)" strokeWidth="1" />
            <g fill="var(--color-secondary-blue)">
              {CHANNEL_2_BARS.map((bar) => (
                <rect
                  key={`c2-${bar.x}`}
                  x={bar.x}
                  y={bar.y}
                  width="3"
                  height={bar.h}
                  rx="1.5"
                />
              ))}
            </g>

            {/* Live Amber Playhead */}
            <line
              x1={playheadX}
              y1="0"
              x2={playheadX}
              y2="96"
              stroke="var(--color-primary)"
              strokeWidth="1.75"
            />
          </svg>
        </div>

        {/* Time Axis */}
        <div className="flex items-center justify-between border-t border-card-border pt-1.5 font-mono text-xs text-on-surface-variant tabular-nums">
          {timeTicks.map((label, idx) => (
            <span key={`tick-${idx}`}>{label}</span>
          ))}
        </div>
      </div>

      {/* Player Controls + 4 Export Links */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleTogglePlay}
            aria-label={isPlaying ? "Tạm dừng" : "Phát"}
            className="inline-flex h-10 w-11 shrink-0 items-center justify-center rounded-lg bg-primary text-on-primary transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            {isPlaying ? (
              <Pause className="h-4 w-4 fill-current" aria-hidden="true" />
            ) : (
              <Play className="h-4 w-4 fill-current" aria-hidden="true" />
            )}
          </button>

          <button
            type="button"
            onClick={() => onSeek(Math.max(0, currentTime - 10))}
            aria-label="Tua lùi 10 giây"
            className="inline-flex h-10 items-center justify-center gap-1 rounded-lg border border-card-border bg-surface px-2.5 text-xs font-mono text-on-surface-variant transition-colors hover:bg-surface-elevated hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>10s</span>
          </button>

          <button
            type="button"
            onClick={() =>
              onSeek(
                effectiveDuration > 0
                  ? Math.min(effectiveDuration, currentTime + 10)
                  : currentTime + 10
              )
            }
            aria-label="Tua tới 10 giây"
            className="inline-flex h-10 items-center justify-center gap-1 rounded-lg border border-card-border bg-surface px-2.5 text-xs font-mono text-on-surface-variant transition-colors hover:bg-surface-elevated hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>10s</span>
          </button>

          <button
            type="button"
            onClick={handleCycleRate}
            aria-label={`Tốc độ phát ${formatRateLabel(currentRate)}`}
            className="inline-flex h-10 shrink-0 items-center justify-center rounded-lg border border-card-border bg-surface px-3 font-mono text-xs font-medium text-on-surface-variant tabular-nums transition-colors hover:bg-surface-elevated hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            {formatRateLabel(currentRate)}
          </button>
        </div>

        {/* 4 Export Links */}
        <div
          role="group"
          aria-label="Xuất định dạng tệp"
          className="flex flex-wrap items-center gap-1.5"
        >
          {files.map((fmt) => (
            <a
              key={fmt}
              href={getDownloadUrl(sessionId, fmt)}
              download
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-card-border bg-surface px-3 py-1.5 font-mono text-xs font-medium text-on-surface transition-colors hover:border-primary hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            >
              <Download
                className="h-3.5 w-3.5 text-on-surface-variant"
                aria-hidden="true"
              />
              <span>.{fmt.toUpperCase()}</span>
            </a>
          ))}
        </div>
      </div>
    </div>
  );
}
