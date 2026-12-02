from pathlib import Path
p=Path('app/vision/evaluator_engine.py')
s=p.read_text(encoding='utf-8')
old='''SCORE_WEIGHTS = {
    'prompt_match': 0.30,
    'contextual_hints': 0.20,
    'reference_match': 0.10,
    'anatomy': 0.15,
    'quality': 0.10,
    'composition': 0.08,
    'artifacts': 0.07,
}
'''
new=old+"""

class ConfidenceValidator:
    """Valida que confidence sea coherente con scores y corrige si es necesario."""

    @staticmethod
    def validate_and_correct(score_1: float, score_2: float, claimed_confidence: float) -> tuple[float, str]:
        diff = abs(score_1 - score_2)
        expected_confidence = 0.5 + min(0.49, (diff / 200.0))
        discrepancy = abs((claimed_confidence or 0.0) - expected_confidence)
        if discrepancy > 0.1:
            return expected_confidence, f"CONFIDENCE_CORRECTED (was {claimed_confidence:.3f})"
        return claimed_confidence or expected_confidence, 'OK'

"""
if old in s:
    s=s.replace(old,new)
else:
    print('SCORE_WEIGHTS block not found')

if 'def _parse_json(self, text: str) -> dict:' in s:
    before, rest = s.split('def _parse_json(self, text: str) -> dict:',1)
    rest2 = rest
    idx = rest2.find('\n        return {}')
    if idx!=-1:
        after = rest2[idx+len('\n        return {}'):]
        new_func = '''def _parse_json(self, text: str) -> dict:
        """Robust JSON parser: tries direct load, then extracts the first balanced JSON object,
        and finally attempts small repairs for truncated outputs."""
        cleaned = (text or '').strip()
        if cleaned.startswith('```'):
            cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned)
            cleaned = re.sub(r'\s*```$', '', cleaned)
        # 1) direct parse
        try:
            return json.loads(cleaned)
        except Exception:
            pass
        # 2) attempt to find a balanced top-level JSON object by scanning braces
        start = cleaned.find('{')
        if start == -1:
            return {}
        in_string = False
        esc = False
        depth = 0
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if ch == '"' and not esc:
                in_string = not in_string
            if ch == '\\' and not esc:
                esc = True
                continue
            else:
                esc = False
            if not in_string:
                if ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0:
                        candidate = cleaned[start:i+1]
                        try:
                            return json.loads(candidate)
                        except Exception:
                            break
        # 3) attempt light repair similar to cascade provider: close open strings/brackets
        idx = cleaned.find('{')
        snippet = cleaned[idx:] if idx!=-1 else cleaned
        reconstructed = []
        in_string = False
        for ch in snippet:
            if ch == '"' and (not reconstructed or reconstructed[-1] != '\\'):
                in_string = not in_string
            reconstructed.append(ch)
        if in_string:
            reconstructed.append('"')
        fixed_str = ''.join(reconstructed)
        open_brackets = fixed_str.count('[') - fixed_str.count(']')
        open_braces = fixed_str.count('{') - fixed_str.count('}')
        fixed_str += ']' * max(0, open_brackets)
        fixed_str += '}' * max(0, open_braces)
        try:
            return json.loads(fixed_str)
        except Exception:
            return {}

'''
        s = before + 'def _parse_json(self, text: str) -> dict:' + new_func + after
    else:
        print('Could not locate _parse_json end')
else:
    print('_parse_json not found')

# add _normalize_parsed at end
if 'def _normalize_parsed(self, parsed: dict) -> dict:' not in s:
    helper = '''
    def _normalize_parsed(self, parsed: dict) -> dict:
        """Normalize parsed JSON to a dict with 'answer' and 'confidence' when possible."""
        if not isinstance(parsed, dict):
            return {}
        out = {}
        # direct answer keys
        for k in ('answer','final_answer','final','winner'):
            v = parsed.get(k)
            if v is not None:
                out['answer'] = str(v)
                break
        # spanish/legacy key names
        if 'recomendacion' in parsed and isinstance(parsed.get('recomendacion'), dict):
            rec = parsed.get('recomendacion')
            if 'imagen_ganadora' in rec:
                out['answer'] = str(rec.get('imagen_ganadora'))
            if 'puntuacion_general' in rec:
                try:
                    conf = float(rec.get('puntuacion_general'))
                    if conf > 1.0:
                        conf = conf / 10.0
                    out['confidence'] = float(max(0.0, min(1.0, conf)))
                except Exception:
                    pass
        # top-level confidence
        if 'confidence' in parsed and parsed.get('confidence') is not None and 'confidence' not in out:
            try:
                out['confidence'] = float(parsed.get('confidence'))
            except Exception:
                pass
        # extra section with scores may contain score_1/score_2 — compute a derived confidence if missing
        if 'confidence' not in out and isinstance(parsed.get('extra'), dict):
            ex = parsed.get('extra')
            if 'score_1' in ex and 'score_2' in ex:
                try:
                    s1 = float(ex.get('score_1'))
                    s2 = float(ex.get('score_2'))
                    # derive confidence from diff (same scale as evaluator):
                    diff = abs(s1 - s2)
                    out['confidence'] = float(max(0.0, min(1.0, 0.5 + min(0.49, diff / 200.0))))
                except Exception:
                    pass
        return out
'''
    s = s + '\n' + helper

p.write_text(s, encoding='utf-8')
print('Patched evaluator_engine.py')
