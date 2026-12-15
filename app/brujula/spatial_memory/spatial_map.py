"""SpatialMap en modo sombra: evidencia XYZ de impactos de rayos.

Solo percepción. No produce salidas motoras, no abre red/UDP/audio y no
importa nada del motor instalado. Ver shadow/CONTRACT.md para el contrato.

Marco y unidades (resumen):
- pose.position: metros en el marco de mundo Unity (Y arriba) del
  *renderer/sensor rig*, NO de la raíz del jugador.
- pose.rotation: quaternion [x, y, z, w] normalizado del rig. Se usa la
  rotación completa, nunca el yaw de cámara.
- ray.origin_local / ray.direction_local: extrínsecos en metros del rig a
  escala 1.0. Si la calibración declara ``extrinsics_scale_with_pose`` el
  origen se multiplica por pose.scale; la dirección solo se rota.
- ray.distance_m: metros de MUNDO (Distance oficial). Nunca se escala.

  hit_world = pose.position + R(q) * (origin_local * s_ext) + distance_m * R(q) * dir_local
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

SCHEMA = "brn.shadow.spatial_map.v1"
FRAME = "unity_world_y_up_renderer_rig"


class Rejected(ValueError):
    """Dato rechazado; ``reason`` es un código corto estable."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------
# Validación básica

def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _vec3(value, name: str, limit: float) -> Tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise Rejected(f"{name}_shape")
    if not all(_finite(c) for c in value):
        raise Rejected(f"{name}_nonfinite")
    if any(abs(c) > limit for c in value):
        raise Rejected(f"{name}_out_of_bounds")
    return (float(value[0]), float(value[1]), float(value[2]))


def _norm(v) -> float:
    return math.sqrt(sum(c * c for c in v))


def _param(value, name: str, lo: float, hi: float, lo_open: bool = False) -> None:
    """Parámetro de configuración finito en [lo, hi] (o (lo, hi] si lo_open)."""
    if not _finite(value) or value > hi or value < lo or (lo_open and value == lo):
        raise Rejected(f"{name}_invalid")


def _str(value, name: str, max_len: int = 64) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise Rejected(f"{name}_invalid")
    return value


def quat_rotate(q, v) -> Tuple[float, float, float]:
    """Rota v por q=[x,y,z,w] (misma fórmula que Quaternion*Vector3 de Unity)."""
    qx, qy, qz, qw = q
    vx, vy, vz = v
    # t = 2 * (q.xyz × v)
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    # v' = v + w*t + q.xyz × t
    return (
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    )


# --------------------------------------------------------------------------
# Contrato

@dataclass(frozen=True)
class Pose:
    stamp: float
    epoch: str
    position: Tuple[float, float, float]
    rotation: Tuple[float, float, float, float]
    scale: float
    seq: int


@dataclass(frozen=True)
class Ray:
    name: str
    stamp: float
    epoch: str
    hit: bool
    distance_m: float
    origin_local: Tuple[float, float, float]
    direction_local: Tuple[float, float, float]
    calibration_id: str


@dataclass(frozen=True)
class RayExtrinsic:
    origin_local: Tuple[float, float, float]
    direction_local: Tuple[float, float, float]


@dataclass(frozen=True)
class Calibration:
    """Calibración aceptada explícitamente por operador/laboratorio.

    No hay calibración por defecto: sin ``accept_calibration`` el mapa
    permanece en estado ``unknown`` y no registra ningún impacto.
    """

    calibration_id: str
    epoch: str
    rays: Dict[str, RayExtrinsic]
    extrinsics_scale_with_pose: bool
    scale_range: Tuple[float, float] = (0.5, 2.0)
    max_range_m: float = 50.0
    position_sigma_m: float = 0.15
    angular_sigma_rad: float = math.radians(2.0)
    origin_tolerance_m: float = 0.01
    direction_tolerance_rad: float = math.radians(1.0)

    def __post_init__(self):
        _str(self.calibration_id, "calibration_id")
        _str(self.epoch, "epoch")
        if not isinstance(self.rays, dict) or not self.rays or len(self.rays) > 64:
            raise Rejected("calibration_no_rays")
        if not isinstance(self.extrinsics_scale_with_pose, bool):
            raise Rejected("extrinsics_scale_with_pose_invalid")
        if not isinstance(self.scale_range, (tuple, list)) or len(self.scale_range) != 2:
            raise Rejected("calibration_scale_range")
        lo, hi = self.scale_range
        if not (_finite(lo) and _finite(hi) and 0.01 <= lo <= hi <= 100.0):
            raise Rejected("calibration_scale_range")
        # Todos finitos y no negativos: la incertidumbre nunca puede ser NaN/negativa.
        _param(self.max_range_m, "max_range_m", 0.0, 10000.0, lo_open=True)
        _param(self.position_sigma_m, "position_sigma_m", 0.0, 100.0)
        _param(self.angular_sigma_rad, "angular_sigma_rad", 0.0, math.pi)
        _param(self.origin_tolerance_m, "origin_tolerance_m", 0.0, 1.0)
        _param(self.direction_tolerance_rad, "direction_tolerance_rad", 0.0, math.pi)
        for name, ext in self.rays.items():
            _str(name, "ray_name")
            if not isinstance(ext, RayExtrinsic):
                raise Rejected("ray_extrinsic_type")
            _vec3(ext.origin_local, "origin_local", 5.0)
            d = _vec3(ext.direction_local, "direction_local", 2.0)
            if abs(_norm(d) - 1.0) > 0.01:
                raise Rejected("direction_local_not_unit")


@dataclass(frozen=True)
class MapConfig:
    voxel_size_m: float = 0.25
    ttl_s: float = 30.0
    max_cells: int = 4096
    max_snapshot_cells: int = 256
    max_age_s: float = 0.25
    max_skew_s: float = 0.05
    max_future_s: float = 0.02
    position_limit_m: float = 10000.0
    quat_norm_tolerance: float = 1e-3
    teleport_min_m: float = 0.5
    max_speed_mps: float = 8.0
    max_pose_gap_s: float = 1.0
    scale_change_tolerance: float = 0.02
    pose_history: int = 16

    def __post_init__(self):
        _param(self.voxel_size_m, "voxel_size_m", 0.01, 100.0)
        _param(self.ttl_s, "ttl_s", 0.0, 86400.0, lo_open=True)
        _param(self.max_age_s, "max_age_s", 0.0, 60.0, lo_open=True)
        _param(self.max_skew_s, "max_skew_s", 0.0, 60.0)
        _param(self.max_future_s, "max_future_s", 0.0, 60.0)
        _param(self.position_limit_m, "position_limit_m", 0.0, 100000.0, lo_open=True)
        _param(self.quat_norm_tolerance, "quat_norm_tolerance", 0.0, 0.5)
        _param(self.teleport_min_m, "teleport_min_m", 0.0, 1000.0)
        _param(self.max_speed_mps, "max_speed_mps", 0.0, 1000.0, lo_open=True)
        _param(self.max_pose_gap_s, "max_pose_gap_s", 0.0, 3600.0, lo_open=True)
        _param(self.scale_change_tolerance, "scale_change_tolerance", 0.0, 1.0)
        for name in ("max_cells", "max_snapshot_cells", "pose_history"):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= 1_000_000:
                raise Rejected(f"{name}_invalid")


def parse_pose(d: dict, cfg: MapConfig) -> Pose:
    if not isinstance(d, dict):
        raise Rejected("pose_type")
    if d.get("valid") is not True:
        raise Rejected("pose_invalid_flag")
    stamp = d.get("stamp")
    if not _finite(stamp):
        raise Rejected("pose_stamp")
    seq = d.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise Rejected("pose_seq")
    pos = _vec3(d.get("position"), "position", cfg.position_limit_m)
    rot = d.get("rotation")
    if not isinstance(rot, (list, tuple)) or len(rot) != 4 or not all(_finite(c) for c in rot):
        raise Rejected("rotation_invalid")
    n = _norm(rot)
    if abs(n - 1.0) > cfg.quat_norm_tolerance:
        raise Rejected("rotation_not_normalized")
    rot = tuple(float(c) / n for c in rot)
    scale = d.get("scale")
    if not _finite(scale) or not (0.01 <= scale <= 100.0):
        raise Rejected("scale_invalid")
    return Pose(float(stamp), _str(d.get("epoch"), "epoch"), pos, rot, float(scale), seq)


def parse_ray(d: dict) -> Ray:
    if not isinstance(d, dict):
        raise Rejected("ray_type")
    if d.get("valid") is not True:
        raise Rejected("ray_invalid_flag")
    hit = d.get("hit")
    if not isinstance(hit, bool):
        raise Rejected("ray_hit_type")
    stamp = d.get("stamp")
    if not _finite(stamp):
        raise Rejected("ray_stamp")
    dist = d.get("distance_m")
    if not _finite(dist) or dist < 0:
        raise Rejected("distance_invalid")
    origin = _vec3(d.get("origin_local"), "origin_local", 5.0)
    direction = _vec3(d.get("direction_local"), "direction_local", 2.0)
    if abs(_norm(direction) - 1.0) > 0.01:
        raise Rejected("direction_local_not_unit")
    return Ray(
        _str(d.get("name"), "ray_name"), float(stamp), _str(d.get("epoch"), "epoch"),
        hit, float(dist), origin, direction, _str(d.get("calibration_id"), "calibration_id"),
    )


# --------------------------------------------------------------------------
# Mapa

@dataclass
class _Cell:
    hits: int
    first: float
    last: float
    sigma_m: float
    sum_xyz: List[float]
    rays: set = field(default_factory=set)


class SpatialMap:
    """Rejilla vóxel 3D de evidencia de impactos. Nunca marca espacio libre.

    Todas las entradas reciben ``now`` (segundos monotónicos del receptor)
    explícitamente; el módulo no lee relojes por sí mismo.
    """

    def __init__(self, config: Optional[MapConfig] = None):
        self.cfg = config or MapConfig()
        self.calibration: Optional[Calibration] = None
        self._cells: Dict[Tuple[int, int, int], _Cell] = {}
        self._poses: List[Pose] = []
        self._last_now: Optional[float] = None
        self._last_ray_stamp: Dict[str, float] = {}
        self._epoch: Optional[str] = None
        # Tras una pose rechazada no se mapea hasta la siguiente pose válida,
        # y solo con poses posteriores a ese rechazo. La evidencia previa se conserva.
        self._pose_blocked: Optional[str] = None
        self._usable_after_seq = -1
        self.segment = 0
        self.last_reset_reason = "init"
        self.counts: Dict[str, int] = {}

    # -- helpers -----------------------------------------------------------
    def _count(self, key: str):
        self.counts[key] = self.counts.get(key, 0) + 1

    def _reset(self, reason: str):
        self._cells.clear()
        self._poses.clear()
        self._usable_after_seq = -1
        self._last_ray_stamp.clear()
        self.segment += 1
        self.last_reset_reason = reason
        self._count("reset_" + reason)

    def _tick(self, now: float):
        if not _finite(now):
            raise Rejected("now_nonfinite")
        if self._last_now is not None and now < self._last_now:
            self._reset("clock_backwards")
        self._last_now = now
        self._expire(now)

    def _expire(self, now: float):
        ttl = self.cfg.ttl_s
        dead = [k for k, c in self._cells.items() if now - c.last > ttl]
        for k in dead:
            del self._cells[k]

    # -- API ---------------------------------------------------------------
    def accept_calibration(self, calibration: Calibration):
        if not isinstance(calibration, Calibration):
            raise Rejected("calibration_type")
        changed = self.calibration is not None and self.calibration != calibration
        self.calibration = calibration
        if changed:
            self._reset("calibration_changed")

    def revoke_calibration(self):
        self.calibration = None
        self._reset("calibration_revoked")

    def ingest_pose(self, data: dict, now: float) -> Pose:
        try:
            self._tick(now)
            pose = parse_pose(data, self.cfg)
            if pose.stamp > now + self.cfg.max_future_s:
                raise Rejected("pose_future")
            if now - pose.stamp > self.cfg.max_age_s:
                raise Rejected("pose_stale")
            last = self._poses[-1] if self._poses else None
            if (last is not None and pose.epoch == self._epoch
                    and pose.seq <= last.seq):
                raise Rejected("pose_seq_not_monotonic")
        except Rejected as e:
            self._block_pose(e.reason)
            raise
        if self._epoch is not None and pose.epoch != self._epoch:
            self._reset("epoch_changed")
        self._epoch = pose.epoch
        last = self._poses[-1] if self._poses else None
        if last is not None:
            dt = pose.stamp - last.stamp
            if dt < 0:
                self._reset("clock_backwards")
            elif dt > self.cfg.max_pose_gap_s:
                self._reset("pose_gap")
            else:
                jump = _norm([a - b for a, b in zip(pose.position, last.position)])
                if jump > max(self.cfg.teleport_min_m, self.cfg.max_speed_mps * dt):
                    self._reset("teleport")
                elif abs(pose.scale - last.scale) > self.cfg.scale_change_tolerance * last.scale:
                    self._reset("scale_changed")
        self._poses.append(pose)
        del self._poses[:-self.cfg.pose_history]
        self._pose_blocked = None
        self._count("pose_accepted")
        return pose

    def _block_pose(self, reason: str):
        self._count("pose_rejected:" + reason)
        self._pose_blocked = reason
        if self._poses:
            self._usable_after_seq = max(self._usable_after_seq, self._poses[-1].seq)

    def ingest_ray(self, data: dict, now: float) -> Optional[Tuple[float, float, float]]:
        """Devuelve el punto de impacto registrado o None si fue un no-hit.

        Lanza Rejected si el rayo no es utilizable. Un rechazo NUNCA modifica
        la evidencia existente (ni la de este rayo ni la de otros).
        """
        try:
            self._tick(now)
            return self._ingest_ray(data, now)
        except Rejected as e:
            self._count("ray_rejected:" + e.reason)
            raise

    def _ingest_ray(self, data: dict, now: float):
        cal = self.calibration
        if cal is None:
            raise Rejected("no_calibration")
        ray = parse_ray(data)
        if ray.calibration_id != cal.calibration_id:
            raise Rejected("calibration_id_mismatch")
        if ray.epoch != cal.epoch:
            raise Rejected("calibration_epoch_mismatch")
        if self._pose_blocked is not None:
            raise Rejected("pose_invalidated")
        if not self._poses:
            raise Rejected("no_pose")
        if ray.epoch != self._epoch:
            raise Rejected("epoch_mismatch")
        ext = cal.rays.get(ray.name)
        if ext is None:
            raise Rejected("ray_not_calibrated")
        if _norm([a - b for a, b in zip(ray.origin_local, ext.origin_local)]) > cal.origin_tolerance_m:
            raise Rejected("extrinsic_origin_mismatch")
        d_ray = _unit(ray.direction_local)
        dot = sum(a * b for a, b in zip(d_ray, _unit(ext.direction_local)))
        if dot < math.cos(cal.direction_tolerance_rad):
            raise Rejected("extrinsic_direction_mismatch")
        if ray.stamp > now + self.cfg.max_future_s:
            raise Rejected("future")
        if now - ray.stamp > self.cfg.max_age_s:
            raise Rejected("stale")
        prev = self._last_ray_stamp.get(ray.name)
        if prev is not None and ray.stamp <= prev:
            raise Rejected("stamp_not_monotonic")
        if ray.distance_m > cal.max_range_m:
            raise Rejected("distance_out_of_range")
        pose = self._nearest_pose(ray.stamp)
        if pose is None:
            raise Rejected("no_pose")
        skew = abs(pose.stamp - ray.stamp)
        if skew > self.cfg.max_skew_s:
            raise Rejected("skew")
        lo, hi = cal.scale_range
        if not (lo <= pose.scale <= hi):
            raise Rejected("scale_out_of_calibration")
        self._last_ray_stamp[ray.name] = ray.stamp
        if not ray.hit:
            # Un no-hit no certifica espacio libre: solo se cuenta.
            self._count("ray_no_hit")
            return None
        s_ext = pose.scale if cal.extrinsics_scale_with_pose else 1.0
        o = quat_rotate(pose.rotation, tuple(c * s_ext for c in ext.origin_local))
        u = _unit(quat_rotate(pose.rotation, ext.direction_local))
        p = tuple(pose.position[i] + o[i] + ray.distance_m * u[i] for i in range(3))
        if any(abs(c) > self.cfg.position_limit_m for c in p):
            raise Rejected("hit_out_of_bounds")
        sigma = (cal.position_sigma_m + ray.distance_m * cal.angular_sigma_rad
                 + self._speed() * skew)
        if not math.isfinite(sigma) or sigma < 0:
            raise Rejected("sigma_invalid")  # defensa; no debería ocurrir
        self._add(p, sigma, ray.name, ray.stamp)
        self._count("ray_hit")
        return p

    def _usable_poses(self) -> List[Pose]:
        return [q for q in self._poses if q.seq > self._usable_after_seq]

    def _nearest_pose(self, stamp: float) -> Optional[Pose]:
        poses = self._usable_poses()
        if not poses:
            return None
        return min(poses, key=lambda q: abs(q.stamp - stamp))

    def _speed(self) -> float:
        poses = self._usable_poses()
        if len(poses) < 2:
            return self.cfg.max_speed_mps  # conservador sin historial
        a, b = poses[-2], poses[-1]
        dt = b.stamp - a.stamp
        if dt <= 0:
            return self.cfg.max_speed_mps
        return min(_norm([x - y for x, y in zip(b.position, a.position)]) / dt,
                   self.cfg.max_speed_mps)

    def _add(self, p, sigma: float, ray_name: str, stamp: float):
        v = self.cfg.voxel_size_m
        key = (math.floor(p[0] / v), math.floor(p[1] / v), math.floor(p[2] / v))
        cell = self._cells.get(key)
        if cell is None:
            if len(self._cells) >= self.cfg.max_cells:
                oldest = min(self._cells, key=lambda k: self._cells[k].last)
                del self._cells[oldest]
                self._count("cell_evicted")
            cell = _Cell(0, stamp, stamp, 0.0, [0.0, 0.0, 0.0])
            self._cells[key] = cell
        cell.hits += 1
        cell.last = max(cell.last, stamp)
        cell.sigma_m = max(cell.sigma_m, sigma)
        for i in range(3):
            cell.sum_xyz[i] += p[i]
        cell.rays.add(ray_name)

    @property
    def cell_count(self) -> int:
        return len(self._cells)

    def state(self, now: float) -> Tuple[str, str]:
        if self.calibration is None:
            return "unknown", "no_calibration"
        if self._pose_blocked is not None:
            return "unknown", "pose_invalid"
        if not self._poses:
            return "unknown", "no_pose"
        pose = self._poses[-1]
        if now - pose.stamp > self.cfg.max_age_s or pose.stamp > now + self.cfg.max_future_s:
            return "unknown", "pose_stale"
        if pose.epoch != self.calibration.epoch:
            return "unknown", "calibration_epoch_mismatch"
        lo, hi = self.calibration.scale_range
        if not (lo <= pose.scale <= hi):
            return "unknown", "scale_out_of_calibration"
        return "active", "ok"

    def snapshot(self, now: float) -> dict:
        """Resumen JSON acotado. Las celdas son evidencia, no un mapa completo."""
        self._tick(now)
        state, reason = self.state(now)
        cells = sorted(self._cells.items(), key=lambda kv: kv[1].last, reverse=True)
        limit = self.cfg.max_snapshot_cells
        out_cells = []
        for key, c in cells[:limit]:
            out_cells.append({
                "voxel": list(key),
                "mean_m": [round(s / c.hits, 3) for s in c.sum_xyz],
                "hits": c.hits,
                "age_s": round(max(0.0, now - c.last), 3),
                "sigma_m": round(c.sigma_m, 3),
                "rays": sorted(c.rays)[:16],
            })
        pose = self._poses[-1] if self._poses and state == "active" else None
        return {
            "schema": SCHEMA,
            "state": state,
            "reason": reason,
            "frame": FRAME,
            "units": "m",
            "epoch": self._epoch,
            "segment": self.segment,
            "last_reset": self.last_reset_reason,
            "calibration_id": self.calibration.calibration_id if self.calibration else None,
            "voxel_size_m": self.cfg.voxel_size_m,
            "ttl_s": self.cfg.ttl_s,
            "rig_position_m": [round(c, 3) for c in pose.position] if pose else None,
            "cells": out_cells if state == "active" else [],
            "cells_total": len(self._cells),
            "truncated": state == "active" and len(cells) > limit,
            "free_space": "unknown",
            "motor_authority": "none",
            "counts": dict(sorted(self.counts.items())[:64]),
        }

    def snapshot_json(self, now: float) -> str:
        return json.dumps(self.snapshot(now), separators=(",", ":"), sort_keys=True)


def _unit(v):
    n = _norm(v)
    if n == 0 or not math.isfinite(n):
        raise Rejected("zero_direction")
    return tuple(c / n for c in v)
