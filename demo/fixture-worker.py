"""Trusted demo worker, installed artifact is data only. No network/filesystem writes."""
import hashlib
import json
from pathlib import Path
import re
import sys


def read_payload(expected):
    raw = Path('descriptor.json').read_bytes()
    if len(raw) > 256 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('DESCRIPTOR_MISMATCH')
    payload = json.loads(raw)
    if (set(payload) != {'schema', 'label', 'numbers'} or payload['schema'] != 'fixture-service@1'
            or payload['label'] not in {'first', 'second'} or type(payload['numbers']) is not list
            or len(payload['numbers']) != 2 or not all(type(x) is int and 0 <= x < 30 for x in payload['numbers'])):
        raise ValueError('DESCRIPTOR_INVALID')
    return payload


def emit(value):
    print(json.dumps(value, separators=(',', ':')), flush=True)


def main():
    if len(sys.argv) != 2 or not re.fullmatch('[0-9a-f]{64}', sys.argv[1]):
        return 2
    expected = sys.argv[1]
    payload = read_payload(expected)
    emit({'phase': 'ready', 'descriptorSha256': expected, 'label': payload['label']})
    line = sys.stdin.readline(100)
    parts = line.strip().split(' ')
    if len(parts) != 2 or parts[0] != 'probe' or not re.fullmatch('[0-9a-f]{64}', parts[1]):
        return 2
    # This byte read and actual computation happen after activation and on a separate process.
    payload = read_payload(expected)
    emit({'phase': 'probe', 'challenge': parts[1], 'descriptorSha256': expected, 'total': sum(payload['numbers'])})
    return 0 if sys.stdin.readline(100) == 'stop\n' else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError):
        sys.exit(2)
