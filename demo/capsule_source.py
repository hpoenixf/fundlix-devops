"""Build the reviewed, code-only supervisor fixture. No loading or signing."""
from inspect import getsource
from pathlib import Path

from protocol.deploy_protocol import need


def _release(version):
    need(type(version) is str and len(version) <= 128, "SUPERVISOR_VERSION_INVALID")
    parts = version.split(".")
    need(len(parts) == 3 and all(p.isascii() and p.isdecimal() and (p == "0" or not p.startswith("0"))
                                 for p in parts), "SUPERVISOR_VERSION_INVALID")
    return tuple(map(int, parts))


def _check_upgrade(version, checkpoint, intent):
    plan = intent["plan"]
    need(intent["operation"] == "deploy" and plan["schema"] == "delivery-plan@2"
         and plan["kind"] == "executor", "SUPERVISOR_DEPLOY_REQUIRED")
    need(checkpoint["activation"]["version"] == version, "SUPERVISOR_VERSION_CHANGED")
    running, proposed = _release(version), _release(plan["version"])
    need(proposed >= running, "SUPERVISOR_DOWNGRADE")
    if proposed == running:
        need(intent["artifact"] == checkpoint["active"], "SUPERVISOR_ARTIFACT_CHANGED")


_ENTRYPOINTS = '''def startup():
    return {version!r}


def supervise(receiver, packet, intent, adapter):
    _check_upgrade(startup(), receiver.ledger.checkpoint(receiver.target), intent)
    return receiver.receive(packet, intent, adapter)


def products(home, target, activation, origin):
    return exercise_products(home, target, activation, origin)
'''


def supervisor_source(version):
    """Only the validated numeric release differs between reviewed builds."""
    _release(version)
    products = Path(__file__).with_name("forward_products.py").read_text(encoding="utf-8")
    # Include the actual checks in the signed bytes, independent of the build module at launch.
    return "\n\n".join((products, getsource(_release), getsource(_check_upgrade),
                        _ENTRYPOINTS.format(version=version)))
