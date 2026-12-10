"""Power-law (Omori-kernel) Hawkes process on liquidation times.

    lambda(t) = nu + sum_{t_i < t} K / (c + t - t_i) ** p

nu  background rate (events / s)
K   kick of each event
c   delay before the kick lands (s)
p   how slowly it fades (p > 1 for a finite total effect)

Branching ratio n = K * c**(1-p) / (p-1): the expected number of events each
event triggers. n >= 1 is explosive.
"""
from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class HawkesParams:
    nu: float = 0.02
    K: float = 0.25
    c: float = 1.0
    p: float = 1.3

    @property
    def branching(self) -> float:
        return self.K * self.c ** (1 - self.p) / (self.p - 1)


def kernel(dt: float, prm: HawkesParams) -> float:
    return prm.K / (prm.c + dt) ** prm.p


def kernel_integral(dt: float, prm: HawkesParams) -> float:
    """Integral of the kernel from 0 to dt."""
    q = 1.0 - prm.p
    return prm.K / q * ((prm.c + dt) ** q - prm.c ** q)


class Intensity:
    """Online excitation for one asset. Events older than `horizon` are dropped
    (their remaining kick is below K / horizon**p, negligible for the trigger)."""

    def __init__(self, prm: HawkesParams, horizon: float = 900.0):
        self.prm = prm
        self.horizon = horizon
        self.events: deque[tuple[float, float]] = deque()   # (time, mark)

    def add(self, t: float, mark: float = 1.0) -> None:
        self.events.append((t, mark))

    def _trim(self, t: float) -> None:
        while self.events and t - self.events[0][0] > self.horizon:
            self.events.popleft()

    def excitation(self, t: float) -> float:
        self._trim(t)
        return sum(m * kernel(t - ti, self.prm) for ti, m in self.events if ti <= t)

    def intensity(self, t: float, nu: float | None = None) -> float:
        return (self.prm.nu if nu is None else nu) + self.excitation(t)

    def count_since(self, t0: float) -> int:
        return sum(1 for ti, _ in self.events if ti >= t0)


def log_likelihood(times: list[float], T: float, prm: HawkesParams, horizon: float = 900.0) -> float:
    """Exact-to-horizon log-likelihood of event times on [0, T] (sorted, all < T)."""
    ll = 0.0
    j0 = 0
    for i, ti in enumerate(times):
        while times[j0] < ti - horizon:
            j0 += 1
        lam = prm.nu + sum(kernel(ti - times[j], prm) for j in range(j0, i))
        if lam <= 0:
            return -math.inf
        ll += math.log(lam)
    comp = prm.nu * T + sum(kernel_integral(min(T - ti, horizon), prm) for ti in times)
    return ll - comp


def fit_grid(times: list[float], T: float,
             Ks=(0.05, 0.1, 0.2, 0.3, 0.5, 0.8), cs=(0.1, 0.3, 1.0, 3.0),
             ps=(1.1, 1.3, 1.6, 2.0, 2.5)) -> tuple[HawkesParams, float]:
    """Coarse maximum-likelihood fit. For each (K, c, p) the best nu is solved in
    closed form-ish by a short 1-D search; non-explosive fits only (n < 1)."""
    if len(times) < 10 or T <= 0:
        return HawkesParams(nu=len(times) / T if T > 0 else 0.0), -math.inf
    best, best_ll = None, -math.inf
    base = len(times) / T
    for K in Ks:
        for c in cs:
            for p in ps:
                trial = HawkesParams(base, K, c, p)
                if trial.branching >= 0.99:
                    continue
                nu0 = max(base * (1 - trial.branching), 1e-6)
                for f in (0.5, 0.75, 1.0, 1.25, 1.5):
                    prm = HawkesParams(nu0 * f, K, c, p)
                    ll = log_likelihood(times, T, prm)
                    if ll > best_ll:
                        best, best_ll = prm, ll
    return best or HawkesParams(nu=base), best_ll


def simulate(prm: HawkesParams, T: float, seed: int = 0, horizon: float = 900.0) -> list[float]:
    """Ogata thinning. Intensity only decays between events, so the intensity just
    after the current time is a valid upper bound until the next event."""
    rng = random.Random(seed)
    lam = Intensity(prm, horizon)
    out: list[float] = []
    t = 0.0
    while t < T:
        bound = prm.nu + lam.excitation(t)   # includes any event at exactly t
        t += rng.expovariate(bound)
        if t >= T:
            break
        if rng.random() * bound <= lam.intensity(t):
            out.append(t)
            lam.add(t)
    return out
