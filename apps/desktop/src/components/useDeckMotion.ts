import { motionSample } from "./AgentDeckLayout";
import { useCallback, useEffect, useRef, useState } from "react";

/** Analytic critically damped spring. Retargeting preserves position and velocity. */
export function useDeckMotion(initial: number, frequency: number) {
  const [position, render] = useState(initial);
  const current = useRef({ position: initial, velocity: 0, frame: 0 });
  const move = useCallback((target: number, immediate = false) => {
    const state = current.current;
    cancelAnimationFrame(state.frame);
    const finish = () => {
      state.position = target;
      state.velocity = 0;
      render(target);
    };
    if (immediate || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return finish();
    const start = performance.now();
    const { position, velocity } = state;
    if (target === position && !velocity) return;
    const tick = (now: number) => {
      const seconds = Math.max(0, (now - start) / 1000);
      const sample = motionSample(position, velocity, target, frequency, seconds);
      state.velocity = sample.velocity;
      state.position = sample.position;
      if (Math.abs(state.position - target) < .0007 && Math.abs(state.velocity) < .02) return finish();
      render(state.position);
      state.frame = requestAnimationFrame(tick);
    };
    state.frame = requestAnimationFrame(tick);
  }, [frequency]);
  useEffect(() => () => cancelAnimationFrame(current.current.frame), []);
  return { position, move, current };
}
