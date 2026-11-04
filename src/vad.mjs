/**
 * Pure VAD (Voice Activity Detection) logic for WebCall.
 * No DOM/React dependencies, testable in Node.js.
 */
export const DEFAULT_VAD_CONFIG = {
  FLOOR_MIN: 0.003,
  FLOOR_MAX: 0.05,
  CALIBRATE_FRAMES: 30,
  SPEECH_OVER_FLOOR: 1.35,
  SILENCE_OVER_FLOOR: 1.15,
  MIN_SPEECH_MS: 180,
  SILENCE_MS: 900,
  ECHO_LEARN_MS: 500,
  MAX_ECHO_RMS: 0.035, // Physical speaker echo rarely exceeds this with AEC; anything louder is caller speech
  BARGE_OVER_ECHO: 3.2,
  BARGE_OVER_FLOOR: 2.0,
  BARGE_MS: 450,
  FRAME_MS: 16, // approx 60fps
};

export class VADProcessor {
  constructor(config = {}) {
    this.cfg = { ...DEFAULT_VAD_CONFIG, ...config };
    this.reset();
  }

  reset() {
    this.noiseFloor = null;
    this.ambient = [];
    this.speechMs = 0;
    this.silenceMs = 0;
    this.peakRms = 0;
    this.agentSpeaking = false;
    this.playStartedAt = 0;
    this.echoPeak = 0;
    this.bargeMs = 0;
    this.bargeOn = true;
  }

  setAgentSpeaking(speaking, timestamp = 0) {
    this.agentSpeaking = speaking;
    if (speaking) {
      this.playStartedAt = timestamp;
      this.echoPeak = 0;
      this.bargeMs = 0;
      this.speechMs = 0;
      this.silenceMs = 0;
      this.peakRms = 0;
    }
  }

  calibrateFromRms(rms) {
    if (this.noiseFloor !== null) return;
    this.ambient.push(rms);
    if (this.ambient.length >= this.cfg.CALIBRATE_FRAMES) {
      const sorted = [...this.ambient].sort((a, b) => a - b);
      const median = sorted[Math.floor(sorted.length / 2)];
      this.noiseFloor = Math.min(Math.max(median, this.cfg.FLOOR_MIN), this.cfg.FLOOR_MAX);
      this.ambient = [];
    }
  }

  processFrame(rms, timestamp = 0) {
    // 1. Noise floor calibration
    if (this.noiseFloor === null) {
      this.calibrateFromRms(rms);
      return { event: "calibrating", rms, floor: this.noiseFloor };
    }

    const floor = this.noiseFloor;
    const frameMs = this.cfg.FRAME_MS;

    // 2. While Agent is Speaking: Barge-in detection with higher threshold + min duration
    if (this.agentSpeaking) {
      this.speechMs = 0;
      this.silenceMs = 0;
      this.peakRms = 0;

      if (!this.bargeOn) {
        return { event: "speaking_deaf", rms };
      }

      const maxAllowedEcho = Math.max(floor * 2.5, this.cfg.MAX_ECHO_RMS);
      const isEarlyLoudSpeech = rms > floor * this.cfg.SPEECH_OVER_FLOOR * this.cfg.BARGE_OVER_FLOOR;

      // Learn initial speaker echo peak only during the ECHO_LEARN_MS learning window,
      // but do not absorb clear caller speech (> maxAllowedEcho) as echo.
      if (timestamp - this.playStartedAt < this.cfg.ECHO_LEARN_MS) {
        if (!isEarlyLoudSpeech) {
          this.echoPeak = Math.min(Math.max(this.echoPeak, rms), maxAllowedEcho);
          return { event: "echo_learning", rms, echoPeak: this.echoPeak };
        }
        // If caller begins speaking loudly during first 500ms, start tracking barge-in immediately
      }

      // Dual-gate barge threshold: higher than learned echo peak AND higher than elevated floor
      const bargeThreshold = Math.max(
        this.echoPeak * this.cfg.BARGE_OVER_ECHO,
        floor * this.cfg.SPEECH_OVER_FLOOR * this.cfg.BARGE_OVER_FLOOR
      );

      if (rms > bargeThreshold) {
        this.bargeMs += frameMs;
        if (this.bargeMs >= this.cfg.BARGE_MS) {
          this.bargeMs = 0;
          this.agentSpeaking = false;
          this.speechMs = this.cfg.BARGE_MS;
          return { event: "barge_in", rms, threshold: bargeThreshold };
        }
      } else {
        this.bargeMs = 0;
      }
      return { event: "agent_speaking", rms, bargeMs: this.bargeMs, threshold: bargeThreshold };
    }

    // 3. While Caller is Speaking (Agent idle/listening)
    const speechBar = floor * this.cfg.SPEECH_OVER_FLOOR;
    const silenceBar = floor * this.cfg.SILENCE_OVER_FLOOR;

    if (rms >= speechBar) {
      this.speechMs += frameMs;
      this.silenceMs = 0;
      this.peakRms = Math.max(this.peakRms, rms);
      return { event: "speech", rms, speechMs: this.speechMs };
    }

    // Voice dropped back to floor
    if (this.speechMs >= this.cfg.MIN_SPEECH_MS) {
      if (rms <= silenceBar) {
        this.silenceMs += frameMs;
        if (this.silenceMs >= this.cfg.SILENCE_MS) {
          const finalSpeech = this.speechMs;
          const finalSilence = this.silenceMs;
          this.speechMs = 0;
          this.silenceMs = 0;
          this.peakRms = 0;
          return { event: "turn_complete", speechMs: finalSpeech, silenceMs: finalSilence };
        }
        return { event: "silence", rms, silenceMs: this.silenceMs };
      } else {
        // Lingering speech / trailing syllables
        this.speechMs += frameMs;
        return { event: "trailing_speech", rms };
      }
    } else {
      // Short spike or noise burst: under MIN_SPEECH_MS
      this.speechMs = 0;
      this.silenceMs = 0;
      this.peakRms = 0;
      return { event: "noise_burst", rms };
    }
  }
}
