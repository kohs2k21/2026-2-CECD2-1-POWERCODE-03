"""Train-only group statistics shared by Trainer and Detector; no implicit fallback except the declared one.

상태 버전(trainer-service.md "학습·전처리" 절):
- `adapter-group-median-v1`: `group_median`·`group_centered`만 있는 세트. 어댑터(`P.adapter_type`)별 학습 중앙값.
- `group-median-v2`: `group_ratio`가 하나라도 있는 세트. v1 항목은 같은 꼴이고, `group_ratio` 항목은 키
  (`adapter_type`, `process_id`) 학습 중앙값 `groups`와 어댑터 학습 중앙값 `fallbackGroups`(+ 각 표본 수)를 든다.
  `group_ratio`가 없는 세트는 v1 그대로 내므로 기존 모델·hash 판독이 바뀌지 않는다.

`group_ratio` 값 = 행 값 ÷ max(키 학습 중앙값, minDenominator). 학습에 없던 키는 그 어댑터의 학습 중앙값으로 나누고
근거를 `adapter_fallback`으로 남긴다(`transform_with_basis`). 어댑터도 학습에 없거나, 키(어댑터·처리 ID)가 비었거나,
행 값이 없으면 값이 없다(0이나 1로 채우지 않음).
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from statistics import median

from feature_runtime import FITTED_OPERATIONS, _evaluate, _number, validate_definitions

FIT_OPERATIONS = FITTED_OPERATIONS
FIT_VERSION = 'adapter-group-median-v1'
FIT_VERSION_V2 = 'group-median-v2'
BASIS_KEY = 'key'
BASIS_ADAPTER_FALLBACK = 'adapter_fallback'


def requires_fit(expression):
    return expression.get('op') in FIT_OPERATIONS


def definitions_hash(definitions):
    validate_definitions(definitions)
    return hashlib.sha256(json.dumps(definitions, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def state_hash(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _text(value):
    return value if isinstance(value, str) and value else None


def _group(raw):
    return _text(raw.get('adapter_type'))


def ratio_key(raw):
    """`group_ratio` 키 문자열 = JSON `["<adapter_type>","<process_id>"]`(구분자 없는 정규 꼴). 둘 중 하나라도 비면 None."""
    adapter, process = _group(raw), _text(raw.get('process_id'))
    if adapter is None or process is None:
        return None
    return json.dumps([adapter, process], ensure_ascii=False, separators=(',', ':'))


def _uses_ratio(definitions):
    return any(item['expression'].get('op') == 'group_ratio' for item in definitions)


def state_version(definitions):
    """그 정의가 써야 하는 상태 버전. `group_ratio`가 있으면 v2, 없으면 v1."""
    return FIT_VERSION_V2 if _uses_ratio(definitions) else FIT_VERSION


def _medians(groups):
    return ({key: str(median(values)) for key, values in sorted(groups.items())},
            {key: len(values) for key, values in sorted(groups.items())})


def fit_features(definitions, rows, *, snapshot_id):
    """Caller supplies train split only; rows with explicit anomaly labels are excluded."""
    digest = definitions_hash(definitions)
    features = {}
    for definition in definitions:
        expression = definition['expression']
        if not requires_fit(expression):
            continue
        ratio = expression['op'] == 'group_ratio'
        groups, fallback = {}, {}
        for row in rows:
            if row.get('label') == 'anomaly':
                continue
            raw = row['raw']
            group = _group(raw)
            value = _evaluate(expression['value'], raw)
            if group is None or value is None or not value.is_finite():
                continue
            if not ratio:
                groups.setdefault(group, []).append(value)
                continue
            fallback.setdefault(group, []).append(value)
            key = ratio_key(raw)
            if key is not None:
                groups.setdefault(key, []).append(value)
        if not groups or (ratio and not fallback):
            raise ValueError('fitted_feature_reference_empty')
        medians, counts = _medians(groups)
        item = {'groups': medians, 'referenceCounts': counts}
        if ratio:
            fallback_medians, fallback_counts = _medians(fallback)
            item.update(fallbackGroups=fallback_medians, fallbackReferenceCounts=fallback_counts,
                        minDenominator=expression['minDenominator'])
        features[definition['name']] = item
    reference = {'snapshotId': str(snapshot_id), 'split': 'train', 'excludedLabel': 'anomaly', 'unknownGroup': 'missing'}
    if _uses_ratio(definitions):
        reference['unknownKey'] = BASIS_ADAPTER_FALLBACK
    return {'version': state_version(definitions), 'definitionsHash': digest, 'features': features, 'reference': reference}


def _valid_groups(groups):
    return isinstance(groups, dict) and bool(groups) and \
        all(isinstance(key, str) and key and _number(value) is not None for key, value in groups.items())


def validate_state(definitions, state):
    """v1·v2 모두 받는다. 버전은 정의가 정한다(`state_version`) — `group_ratio` 세트에 v1 상태, 그 밖의 세트에 v2 상태는 거절."""
    fitted = {item['name']: item['expression'] for item in definitions if requires_fit(item['expression'])}
    if not isinstance(state, dict) or state.get('version') != state_version(definitions) or \
            state.get('definitionsHash') != definitions_hash(definitions) or \
            not isinstance(state.get('features'), dict) or set(state['features']) != set(fitted) or \
            not isinstance(state.get('reference'), dict) or state['reference'].get('split') != 'train':
        raise ValueError('preprocessing_definition_mismatch')
    for name, item in state['features'].items():
        if not isinstance(item, dict) or not _valid_groups(item.get('groups')):
            raise ValueError('invalid_preprocessing_state')
        if fitted[name]['op'] == 'group_ratio' and (
                not _valid_groups(item.get('fallbackGroups')) or
                item.get('minDenominator') != fitted[name]['minDenominator']):
            raise ValueError('invalid_preprocessing_state')


def _ratio(expression, item, raw):
    """(값 | None, 근거 key/adapter_fallback | None)."""
    value = _evaluate(expression['value'], raw)
    key = ratio_key(raw)
    if value is None or key is None:
        return None, None
    reference, basis = item['groups'].get(key), BASIS_KEY
    if reference is None:
        reference, basis = item['fallbackGroups'].get(_group(raw)), BASIS_ADAPTER_FALLBACK
    if reference is None:
        return None, None
    return value / max(Decimal(reference), Decimal(item['minDenominator'])), basis


def transform_with_basis(definitions, raw, state):
    """`transform`과 같은 값 + `group_ratio` 변수별 근거 `{name: "key" | "adapter_fallback"}`(값이 있는 변수만)."""
    validate_definitions(definitions)
    validate_state(definitions, state)
    values, missing, basis = {}, [], {}
    for definition in definitions:
        expression = definition['expression']
        name = definition['name']
        used = None
        if expression['op'] == 'group_ratio':
            value, used = _ratio(expression, state['features'][name], raw)
        elif requires_fit(expression):
            reference = state['features'][name]['groups'].get(_group(raw))
            value = Decimal(reference) if reference is not None else None
            if value is not None and expression['op'] == 'group_centered':
                original = _evaluate(expression['value'], raw)
                value = original - value if original is not None else None
        else:
            value = _evaluate(expression, raw)
        values[name] = str(value) if value is not None and value.is_finite() else None
        if values[name] is None:
            missing.append(name)
        elif used is not None:
            basis[name] = used
    return values, missing, basis


def transform(definitions, raw, state):
    values, missing, _basis = transform_with_basis(definitions, raw, state)
    return values, missing
