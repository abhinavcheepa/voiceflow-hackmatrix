import { test } from 'node:test';
import assert from 'node:assert/strict';
import { VADProcessor } from './vad.mjs';

test('VAD: Calibrates noise floor from ambient samples', () => {
  const vad = new VADProcessor({ CALIBRATE_FRAMES: 10 });
  for (let i = 0; i < 10; i++) {
    const res = vad.processFrame(0.010);
  }
  // 11th frame is active
  const res = vad.processFrame(0.010);
  assert.notEqual(res.event, 'calibrating');
  assert.ok(vad.noiseFloor >= 0.003 && vad.noiseFloor <= 0.05);
});

test('VAD: Synthetic RMS Sequence 1 - Echo only while agent speaks does NOT barge-in', () => {
  const vad = new VADProcessor();
  // Calibrate floor = 0.010
  for (let i = 0; i < 30; i++) vad.processFrame(0.010);
  assert.equal(vad.noiseFloor, 0.010);

  // Agent starts speaking at t = 1000
  vad.setAgentSpeaking(true, 1000);

  let bargeEvents = 0;
  // Playback for 3000ms with speaker acoustic echo leaking to mic at rms = 0.025
  for (let t = 1000; t <= 4000; t += 16) {
    const res = vad.processFrame(0.025, t);
    if (res.event === 'barge_in') bargeEvents++;
  }

  assert.equal(bargeEvents, 0, 'Echo alone must never trigger barge-in');
  assert.equal(vad.agentSpeaking, true);
});

test('VAD: Synthetic RMS Sequence 2 - Caller barge-in cuts through TTS after learning echo', () => {
  const vad = new VADProcessor();
  for (let i = 0; i < 30; i++) vad.processFrame(0.010);

  // Agent speaks starting at t = 1000
  vad.setAgentSpeaking(true, 1000);

  // Echo learning period (500ms): echo is rms = 0.020
  for (let t = 1000; t < 1550; t += 16) {
    const res = vad.processFrame(0.020, t);
    assert.notEqual(res.event, 'barge_in');
  }

  // Caller interrupts loudly (rms = 0.085 > 0.020 * 3.2 = 0.064) sustained for 500ms (> 450ms)
  let bargedAt = null;
  for (let t = 1550; t <= 2100; t += 16) {
    const res = vad.processFrame(0.085, t);
    if (res.event === 'barge_in') {
      bargedAt = t;
      break;
    }
  }

  assert.ok(bargedAt !== null, 'Caller speech over echo must trigger barge_in');
  assert.equal(vad.agentSpeaking, false, 'VAD agentSpeaking must become false after barge-in');
  assert.equal(vad.speechMs, 450, 'Speech counter starts seeded with barge duration');
});

test('VAD: Synthetic RMS Sequence 3 - Short noise burst does not trigger a turn', () => {
  const vad = new VADProcessor();
  for (let i = 0; i < 30; i++) vad.processFrame(0.010);

  // Short click / tap (3 frames = 48ms < MIN_SPEECH_MS 180ms)
  vad.processFrame(0.035);
  vad.processFrame(0.035);
  vad.processFrame(0.035);

  // Return to silence for 1000ms
  let turnCompleted = false;
  for (let i = 0; i < 60; i++) {
    const res = vad.processFrame(0.010);
    if (res.event === 'turn_complete') turnCompleted = true;
  }

  assert.equal(turnCompleted, false, 'Noise burst shorter than MIN_SPEECH_MS must not trigger turn');
});

test('VAD: Synthetic RMS Sequence 4 - Valid caller speech followed by pause triggers turn_complete', () => {
  const vad = new VADProcessor();
  for (let i = 0; i < 30; i++) vad.processFrame(0.010);

  // Caller speaks "Namaste mujhe appointment chahiye" (40 frames = 640ms at rms 0.030)
  for (let i = 0; i < 40; i++) {
    const res = vad.processFrame(0.030);
    assert.equal(res.event, 'speech');
  }

  // Caller pauses (silence at rms 0.010 for 900ms = ~57 frames)
  let turnEvent = null;
  for (let i = 0; i < 60; i++) {
    const res = vad.processFrame(0.010);
    if (res.event === 'turn_complete') {
      turnEvent = res;
      break;
    }
  }

  assert.ok(turnEvent !== null, 'Expected turn_complete after 900ms silence');
  assert.ok(turnEvent.speechMs >= 640);
  assert.ok(turnEvent.silenceMs >= 900);
});

test('VAD: Synthetic RMS Sequence 5 - Caller speaks during first 500ms (echo learning) does not lock out and triggers barge-in', () => {
  const vad = new VADProcessor();
  for (let i = 0; i < 30; i++) vad.processFrame(0.010);
  assert.equal(vad.noiseFloor, 0.010);

  // Agent speaks starting at t = 1000
  vad.setAgentSpeaking(true, 1000);

  // Caller starts interrupting early at t = 1100 (inside 500ms echo window) with rms = 0.080
  let bargedAt = null;
  for (let t = 1000; t <= 1800; t += 16) {
    const rms = (t >= 1100) ? 0.080 : 0.015;
    const res = vad.processFrame(rms, t);
    if (res.event === 'barge_in') {
      bargedAt = t;
      break;
    }
  }

  assert.ok(bargedAt !== null, 'Early speech starting during 0-500ms window must still trigger barge-in');
  assert.ok(bargedAt <= 1650, `Barge-in should fire after ~450ms of sustained speech (got ${bargedAt})`);
  assert.equal(vad.agentSpeaking, false);
});

