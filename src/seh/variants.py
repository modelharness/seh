"""Compile product configurations against explicit, revision-bound Capella identities."""
import re

from .evidence import digest
from .inspection import InspectionError


def require(condition, message):
    if not condition:
        raise InspectionError("Variants: " + message)


def compile_family(spec, data):
    require(spec.get("schema_version") == 1, "unsupported schema")
    for key in ("model_digest", "evidence_digest"):
        require(spec.get(key) == data[key], "stale " + key)
    nodes = data["elements"]
    rel = data["relations"]
    owners = {(r["source"],r["target"]) for r in rel if r["type"] == "ComponentFunctionalAllocation"}
    links = {(r["source"],r["target"]) for r in rel if r["type"] == "FunctionRealization"}
    flows = [r for r in rel if r["type"] == "FunctionalExchange"]
    provider_ids = set()
    providers = spec["providers"]
    require(providers and spec["products"], "empty family")
    for key, item in providers.items():
        require(key != "Everyday" and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key), "invalid provider key")
        fn = item["function"]
        require(fn not in provider_ids and nodes.get(fn,{}).get("layer") == "PA", "invalid or duplicate provider")
        require((item["component"],fn) in owners, "wrong provider allocation")
        require((fn,spec["service"]) in links, "wrong logical service")
        require(all(any((f["source"],f["target"]) == pair for f in flows)
                    for pair in [(spec["dispatch"],fn),(fn,spec["join"])]), "missing provider flow")
        require(item["requires"] and all(isinstance(s,str) and s.strip() for s in item["requires"]),
                "missing provider capability")
        provider_ids.add(fn)
    require(provider_ids == {s for s,t in links if t == spec["service"]}, "unclassified service implementation")
    common = spec["common"]
    require(common and len(set(common)) == len(common) and not set(common) & provider_ids,
            "invalid common path")
    require(all(nodes.get(i,{}).get("layer") == "PA" for i in common), "unknown common function")
    for a,b in zip(common,common[1:]):
        require(any(f["source"] == a and f["target"] == b for f in flows), "missing shared bypass or output flow")
    require(len(common) >= 2 and common[1] == spec["join"], "invalid fallback selection")
    require(any(f["source"] == common[0] and f["target"] == spec["dispatch"] for f in flows),
            "missing input to dispatch")
    products = []
    seen = set()
    for product in spec["products"]:
        key = product["id"]
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}",key) and key.lower() not in seen
                and not re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])",key,re.I),
                "invalid or duplicate product ID")
        require(set(product) == {"id","providers","default","capabilities"}, "unexpected product fields")
        seen.add(key.lower())
        enabled = product["providers"]
        require(isinstance(enabled,list) and enabled and len(set(enabled)) == len(enabled) and set(enabled) <= providers.keys(),
                "unknown, empty or duplicate provider selection")
        require(product["default"] in enabled, "default must be one enabled provider")
        require(isinstance(product["capabilities"],list), "expected capability list")
        for p in enabled:
            require(set(providers[p]["requires"]) <= set(product["capabilities"]), key+" cannot host "+p)
        excluded = provider_ids - {providers[p]["function"] for p in enabled}
        excluded |= {v["component"] for k,v in providers.items() if k not in enabled}
        traces = []
        for t in data["traces"]:
            paths = [p for p in t["paths"] if not p["missing"] and not excluded.intersection(p["steps"].values())]
            require(paths, "no complete path for "+t["requirement_id"]+" in "+key)
            traces.append(dict(requirement_id=t["requirement_id"],paths=paths))
        config = dict(**product, excluded=sorted(excluded), traces=traces,
                      modes={**{k:[common[0],spec["dispatch"],providers[k]["function"],*common[1:]]
                                for k in enabled},"Everyday":common},
                      selection="one_provider_or_bypass",
                      model_digest=data["model_digest"],evidence_digest=data["evidence_digest"],
                      family_digest=digest(spec),
                      exchanges=[f["id"] for f in flows if not {f["source"],f["target"]} & excluded],
                      criteria=[dict(requirement_id=c["requirement_id"],criterion_id=c["criterion_id"],
                                     criterion=c["criterion"],status="not_run")
                                for c in data["verification"]["criteria"]])
        config["configuration_digest"] = digest(config)
        products.append(config)
    return {**spec, "products":products}
