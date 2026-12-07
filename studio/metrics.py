"""VoxCPM log adapter. Audio-generation progress is never training progress."""
import json
import math
import re

NUMBER = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'


def parse_metrics(text):
    points = {}
    for line in text.splitlines():
        match = re.search(r'\[(train|val|eval)\]\s*step\s+(\d+)\s*:', line, re.I)
        if match:
            phase, step = match[1].lower(), int(match[2])
            phase = 'val' if phase == 'eval' else phase
            values = {k: float(v) for k, v in re.findall(r'([\w/]+)\s*:\s*('+NUMBER+r')', line)}
            total = values.get('loss/total')
            if total is None and 'loss/diff' in values and 'loss/stop' in values:
                total = values['loss/diff'] + values['loss/stop']
            if total is not None and math.isfinite(total):
                points[(phase, step)] = dict(series=phase, step=step, loss=total)
        try:
            row = json.loads(line)
            if isinstance(row, dict) and 'mean_seeded_loss' in row:
                value = float(row['mean_seeded_loss'])
                if math.isfinite(value):
                    step = int(row['completed_updates'])
                    points[('val_seeded', step)] = dict(series='val_seeded', step=step, loss=value)
        except (ValueError, TypeError, KeyError):
            pass
    return sorted(points.values(), key=lambda p: (p['step'], p['series']))


def summarize(points, total_steps=0):
    validation = [p for p in points if p['series'] == 'val_seeded']
    if not validation:
        validation = [p for p in points if p['series'] == 'val']
    best = min(validation, key=lambda p: p['loss']) if validation else None
    last = max((p['step'] for p in points), default=0)
    return dict(best_validation=best, last_observed_step=last,
                progress=min(last/total_steps, 1) if total_steps else None)
