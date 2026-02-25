#!/usr/bin/env python3
# build_rag_corpus.py
#
# Корпус для RAG (фиксированный):
# - docs: выгрузка HTML/PDF (sitemap/crawl) -> .md/.pdf + metadata.jsonl
# - catalogs:
#   - zigbee-herdsman-converters (GitHub snapshot) -> .md cards (+ optional raw)
#   - @zwave-js/config (NPM tarball) -> .md cards + raw .json
#
# Требования:
#   pip install requests beautifulsoup4
# Опционально (лучшее извлечение HTML -> markdown):
#   pip install trafilatura
#
# Примеры:
#   # 1) Документация Zigbee2MQTT (sitemap -> fallback crawl)
#   python3 build_rag_corpus.py zigbee2mqtt-docs --out data/kb --max-pages 600
#
#   # 2) Каталог Zigbee (zigbee-herdsman-converters)
#   python3 build_rag_corpus.py zhc-catalog --out data/kb --ref v26.10.0 --keep-raw
#
#   # 3) Каталог Z-Wave (@zwave-js/config)
#   python3 build_rag_corpus.py zwave-config --out data/kb --version 15.2.1 --max-devices 5000
#
#   # 4) Все вместе (короткий demo)
#   python3 build_rag_corpus.py all --out data/kb --zhc-ref v26.10.0 --zwave-version 15.2.1 --max-pages 400 --max-devices 3000
#
import argparse
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import time
import zipfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

try:
    import trafilatura  # type: ignore
except Exception:
    trafilatura = None


# -----------------------------
# Common utils
# -----------------------------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_url(u: str) -> str:
    p = urlparse(u.strip())
    path = p.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    return urlunparse((p.scheme, p.netloc, path, p.params, p.query, ""))


def is_same_domain(url: str, base: str) -> bool:
    return urlparse(url).netloc.lower() == urlparse(base).netloc.lower()


def safe_relpath_from_url(url: str) -> str:
    p = urlparse(url)
    host = p.netloc.replace(":", "_")
    path = p.path.strip("/") or "index"
    q = p.query.strip()
    q_part = ""
    if q:
        q_part = "__q_" + hashlib.sha1(q.encode("utf-8")).hexdigest()[:10]
    rel = os.path.join(host, path + q_part)
    rel = re.sub(r"[^\w\-/\.]+", "_", rel)
    return rel


@dataclass
class MetaRecord:
    id: str
    source: str                # e.g. zigbee2mqtt-docs | zhc | zwave-js-config
    protocol: Optional[str]    # zigbee | zwave | matter | None
    kind: str                  # html|pdf|json|code|md
    title: Optional[str]
    origin: Optional[str]      # URL or package/repo ref
    saved_path: str            # relative to out_dir
    raw_path: Optional[str]    # relative to out_dir
    sha256: str
    retrieved_at: str
    extra: Dict


def write_meta(meta_path: str, rec: MetaRecord) -> None:
    with open(meta_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")


def fetch(session: requests.Session, url: str, timeout: int, retries: int, delay: float) -> Tuple[Optional[requests.Response], Optional[bytes]]:
    last = None
    for _ in range(retries + 1):
        try:
            r = session.get(url, timeout=timeout, allow_redirects=True)
            data = r.content
            if delay:
                time.sleep(delay)
            return r, data
        except Exception as e:
            last = e
            if delay:
                time.sleep(delay)
    print(f"[ERROR] fetch failed: {url} err={last}", file=sys.stderr)
    return None, None


# -----------------------------
# HTML extraction (docs)
# -----------------------------
def extract_html_to_md(html_bytes: bytes, url: str) -> Tuple[Optional[str], str]:
    html = html_bytes.decode("utf-8", errors="ignore")

    if trafilatura is not None:
        try:
            md = trafilatura.extract(
                html,
                url=url,
                include_comments=False,
                include_tables=True,
                output_format="markdown",
                favor_precision=True,
            )
            if md:
                soup = BeautifulSoup(html, "html.parser")
                title = soup.title.get_text(strip=True) if soup.title else None
                return title, md.strip()
        except Exception:
            pass

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    title = soup.title.get_text(strip=True) if soup.title else None
    main = soup.find("main") or soup.find("article") or soup.body
    text = main.get_text("\n", strip=True) if main else soup.get_text("\n", strip=True)

    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    md = "\n\n".join(lines)
    return title, md


def parse_sitemap(session: requests.Session, sitemap_url: str, timeout: int, retries: int, delay: float) -> List[str]:
    r, data = fetch(session, sitemap_url, timeout, retries, delay)
    if r is None or data is None or r.status_code >= 400:
        return []
    xml = data.decode("utf-8", errors="ignore")
    locs = re.findall(r"<loc>\s*([^<]+)\s*</loc>", xml, flags=re.IGNORECASE)
    return [normalize_url(x) for x in locs]


def crawl_site(
    session: requests.Session,
    start_url: str,
    timeout: int,
    retries: int,
    delay: float,
    max_pages: int,
    same_domain_only: bool,
    include_pat: Optional[re.Pattern],
    exclude_pat: Optional[re.Pattern],
) -> List[str]:
    start_url = normalize_url(start_url)
    visited: Set[str] = set()
    queue: List[str] = [start_url]
    out: List[str] = []

    def keep(u: str) -> bool:
        if exclude_pat and exclude_pat.search(u):
            return False
        if include_pat and not include_pat.search(u):
            return False
        return True

    while queue and len(out) < max_pages:
        url = normalize_url(queue.pop(0))
        if url in visited:
            continue
        visited.add(url)

        if same_domain_only and not is_same_domain(url, start_url):
            continue
        if not keep(url):
            continue

        r, data = fetch(session, url, timeout, retries, delay)
        if r is None or data is None:
            continue

        ct = (r.headers.get("content-type") or "").lower()
        if "application/pdf" in ct or url.lower().endswith(".pdf"):
            out.append(url)
            continue

        if "text/html" not in ct and "application/xhtml" not in ct:
            # прочее: можно сохранить как "other", но обычно не нужно
            out.append(url)
            continue

        out.append(url)
        try:
            soup = BeautifulSoup(data.decode("utf-8", errors="ignore"), "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if not href or href.startswith("mailto:") or href.startswith("javascript:"):
                    continue
                nxt = normalize_url(urljoin(url, href))
                if same_domain_only and not is_same_domain(nxt, start_url):
                    continue
                if nxt not in visited and keep(nxt):
                    queue.append(nxt)
        except Exception:
            pass

    return out


def save_doc_md_or_pdf(
    out_dir: str,
    url: str,
    content_type: str,
    data: bytes,
    keep_raw_html: bool,
) -> Tuple[str, Optional[str], str, str, Optional[str]]:
    rel = safe_relpath_from_url(url)
    base = os.path.join(out_dir, "docs", rel)
    ensure_dir(os.path.dirname(base))

    ct = (content_type or "").lower()
    is_pdf = ("application/pdf" in ct) or url.lower().endswith(".pdf")
    if is_pdf:
        path = base + ".pdf"
        with open(path, "wb") as f:
            f.write(data)
        return os.path.relpath(path, out_dir), None, sha256_bytes(data), "pdf", None

    # html -> md
    title, md = extract_html_to_md(data, url)
    md_payload = []
    if title:
        md_payload.append(f"# {title}\n")
    md_payload.append(f"Source: {url}\n")
    md_payload.append("---\n")
    md_payload.append(md.strip())
    md_bytes = ("\n".join(md_payload).strip() + "\n").encode("utf-8", errors="ignore")

    md_path = base + ".md"
    with open(md_path, "wb") as f:
        f.write(md_bytes)

    raw_path_rel = None
    if keep_raw_html:
        raw_path = base + ".raw.html"
        with open(raw_path, "wb") as f:
            f.write(data)
        raw_path_rel = os.path.relpath(raw_path, out_dir)

    return os.path.relpath(md_path, out_dir), raw_path_rel, sha256_bytes(md_bytes), "html", title


# -----------------------------
# GitHub snapshot (zigbee-herdsman-converters)
# -----------------------------
def download_github_zip(session: requests.Session, owner: str, repo: str, ref: str, out_dir: str, timeout: int, retries: int, delay: float) -> str:
    # codeload: https://codeload.github.com/{owner}/{repo}/zip/{ref}
    url = f"https://codeload.github.com/{owner}/{repo}/zip/{ref}"
    r, data = fetch(session, url, timeout, retries, delay)
    if r is None or data is None or r.status_code >= 400:
        raise RuntimeError(f"GitHub zip download failed: {url} status={getattr(r,'status_code',None)}")
    snap_dir = os.path.join(out_dir, "snapshots", "github")
    ensure_dir(snap_dir)
    zip_path = os.path.join(snap_dir, f"{owner}_{repo}_{ref}.zip")
    with open(zip_path, "wb") as f:
        f.write(data)
    return zip_path


def extract_zip(zip_path: str, dest_dir: str) -> str:
    ensure_dir(dest_dir)
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(dest_dir)
        # GitHub zip обычно содержит один корневой каталог
        roots = {p.split("/")[0] for p in z.namelist() if "/" in p}
    # вернём единственный root, если возможно
    if len(roots) == 1:
        return os.path.join(dest_dir, next(iter(roots)))
    return dest_dir


def autodetect_dir(root: str, candidates: List[str]) -> Optional[str]:
    # Пробуем точные относительные пути
    for rel in candidates:
        p = os.path.join(root, rel)
        if os.path.isdir(p):
            return p
    # Иначе: ищем по имени
    best = None
    best_score = -1
    for dirpath, dirnames, filenames in os.walk(root):
        base = os.path.basename(dirpath).lower()
        if base != "devices":
            continue
        # оценка: много .js/.ts файлов
        score = sum(1 for fn in filenames if fn.endswith(".js") or fn.endswith(".ts"))
        if score > best_score:
            best_score = score
            best = dirpath
    return best


_ZHC_FIELD_RE = {
    "vendor": re.compile(r"\bvendor\s*:\s*['\"]([^'\"]+)['\"]"),
    "model": re.compile(r"\bmodel\s*:\s*['\"]([^'\"]+)['\"]"),
    "description": re.compile(r"\bdescription\s*:\s*['\"]([^'\"]+)['\"]"),
    "zigbeeModel": re.compile(r"\bzigbeeModel\s*:\s*\[([^\]]+)\]"),
    "fingerprint": re.compile(r"\bfingerprint\s*:\s*\[([^\]]+)\]"),
}


def extract_zhc_cards(
    repo_root: str,
    out_dir: str,
    meta_path: str,
    ref: str,
    keep_raw: bool,
    max_files: int,
) -> int:
    devices_dir = autodetect_dir(repo_root, ["src/devices", "src/devices.ts", "devices"])
    if devices_dir is None or not os.path.isdir(devices_dir):
        print(f"[WARN] zhc devices dir not found under {repo_root}", file=sys.stderr)
        return 0

    target_dir = os.path.join(out_dir, "catalogs", "zigbee", "zhc")
    ensure_dir(target_dir)

    count = 0
    for dirpath, _, filenames in os.walk(devices_dir):
        for fn in filenames:
            if not (fn.endswith(".js") or fn.endswith(".ts")):
                continue
            src_path = os.path.join(dirpath, fn)
            rel_src = os.path.relpath(src_path, repo_root)

            try:
                raw = open(src_path, "rb").read()
            except Exception:
                continue

            raw_text = raw.decode("utf-8", errors="ignore")
            vendor = _ZHC_FIELD_RE["vendor"].search(raw_text)
            model = _ZHC_FIELD_RE["model"].search(raw_text)
            desc = _ZHC_FIELD_RE["description"].search(raw_text)

            title = None
            if vendor and model:
                title = f"{vendor.group(1)} — {model.group(1)}"
            elif model:
                title = model.group(1)
            else:
                title = fn

            # Короткий “карточный” md (для RAG-ретривала)
            md = []
            md.append(f"# {title}\n")
            md.append("Source:\n")
            md.append(f"- repo: Koenkk/zigbee-herdsman-converters\n")
            md.append(f"- ref: {ref}\n")
            md.append(f"- path: {rel_src}\n")
            md.append("\n---\n")
            md.append("## Extracted fields\n")
            if vendor:
                md.append(f"- vendor: {vendor.group(1)}\n")
            if model:
                md.append(f"- model: {model.group(1)}\n")
            if desc:
                md.append(f"- description: {desc.group(1)}\n")

            # добавим кусок кода (ограниченно), чтобы не раздувать корпус
            snippet = raw_text[:4000].strip()
            md.append("\n## Snippet\n```text\n")
            md.append(snippet)
            md.append("\n```\n")

            out_rel = os.path.join("catalogs", "zigbee", "zhc", re.sub(r"[^\w\-.]+", "_", f"{title}_{hashlib.sha1(rel_src.encode()).hexdigest()[:8]}") + ".md")
            out_path = os.path.join(out_dir, out_rel)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("".join(md))

            raw_rel = None
            if keep_raw:
                raw_rel = out_rel.replace(".md", ".raw.ts" if fn.endswith(".ts") else ".raw.js")
                raw_path = os.path.join(out_dir, raw_rel)
                with open(raw_path, "wb") as f:
                    f.write(raw)

            rec = MetaRecord(
                id=hashlib.sha1(f"zhc|{ref}|{rel_src}".encode("utf-8")).hexdigest(),
                source="zhc",
                protocol="zigbee",
                kind="code",
                title=title,
                origin=f"Koenkk/zigbee-herdsman-converters@{ref}",
                saved_path=out_rel,
                raw_path=raw_rel,
                sha256=sha256_bytes(open(out_path, "rb").read()),
                retrieved_at=now_iso(),
                extra={"repo_path": rel_src, "devices_dir": os.path.relpath(devices_dir, repo_root)},
            )
            write_meta(meta_path, rec)

            count += 1
            if count >= max_files:
                return count

    return count


# -----------------------------
# NPM tarball (@zwave-js/config)
# -----------------------------
def npm_resolve_tarball(session: requests.Session, package: str, version: str, timeout: int, retries: int, delay: float) -> str:
    url = f"https://registry.npmjs.org/{package}/{version}"
    r, data = fetch(session, url, timeout, retries, delay)
    if r is None or data is None or r.status_code >= 400:
        raise RuntimeError(f"NPM resolve failed: {url} status={getattr(r,'status_code',None)}")
    payload = json.loads(data.decode("utf-8", errors="ignore"))
    dist = payload.get("dist") or {}
    tarball = dist.get("tarball")
    if not tarball:
        raise RuntimeError(f"NPM tarball missing for {package}@{version}")
    return tarball


def download_npm_tgz(session: requests.Session, tarball_url: str, out_dir: str, timeout: int, retries: int, delay: float, name: str) -> str:
    r, data = fetch(session, tarball_url, timeout, retries, delay)
    if r is None or data is None or r.status_code >= 400:
        raise RuntimeError(f"NPM tgz download failed: {tarball_url} status={getattr(r,'status_code',None)}")
    snap_dir = os.path.join(out_dir, "snapshots", "npm")
    ensure_dir(snap_dir)
    tgz_path = os.path.join(snap_dir, name)
    with open(tgz_path, "wb") as f:
        f.write(data)
    return tgz_path


def extract_tgz(tgz_path: str, dest_dir: str) -> str:
    ensure_dir(dest_dir)
    with tarfile.open(tgz_path, "r:gz") as tf:
        tf.extractall(dest_dir)
    # npm tarball обычно содержит top folder "package/"
    pkg_root = os.path.join(dest_dir, "package")
    return pkg_root if os.path.isdir(pkg_root) else dest_dir


def zwave_json_to_md(j: Dict) -> Tuple[str, str]:
    manufacturer = j.get("manufacturer")
    label = j.get("label")
    desc = j.get("description")
    title = " — ".join([x for x in [manufacturer, label, desc] if x]) or label or "Z-Wave device"
    lines = [f"# {title}\n", "---\n", "## Fields\n"]
    for k in ["manufacturer", "manufacturerId", "label", "description"]:
        if k in j:
            lines.append(f"- {k}: {j.get(k)}\n")
    if "devices" in j and isinstance(j["devices"], list):
        lines.append("\n## Device identifiers\n")
        for d in j["devices"][:20]:
            pt = d.get("productType")
            pid = d.get("productId")
            zaid = d.get("zwaveAllianceId")
            lines.append(f"- productType={pt}, productId={pid}, zwaveAllianceId={zaid}\n")
        if len(j["devices"]) > 20:
            lines.append(f"- ... ({len(j['devices'])-20} more)\n")
    if "firmwareVersion" in j:
        lines.append("\n## Firmware\n")
        lines.append(f"- {j['firmwareVersion']}\n")
    if "metadata" in j:
        lines.append("\n## Metadata\n")
        # кратко, без раздувания
        try:
            lines.append(json.dumps(j["metadata"], ensure_ascii=False)[:2000] + "\n")
        except Exception:
            pass
    return title, "".join(lines)


def extract_zwave_config(
    pkg_root: str,
    out_dir: str,
    meta_path: str,
    version: str,
    max_devices: int,
    keep_raw_json: bool,
) -> int:
    # В пакете: package/config/devices/...
    devices_root = os.path.join(pkg_root, "config", "devices")
    if not os.path.isdir(devices_root):
        raise RuntimeError(f"devices dir not found: {devices_root}")

    target_dir = os.path.join(out_dir, "catalogs", "zwave", f"zwave_js_config_{version}")
    ensure_dir(target_dir)

    count = 0
    for dirpath, _, filenames in os.walk(devices_root):
        for fn in filenames:
            if not fn.endswith(".json"):
                continue
            src_path = os.path.join(dirpath, fn)
            rel = os.path.relpath(src_path, pkg_root)

            raw = open(src_path, "rb").read()
            try:
                j = json.loads(raw.decode("utf-8", errors="ignore"))
            except Exception:
                continue

            title, md = zwave_json_to_md(j)

            base_name = re.sub(r"[^\w\-.]+", "_", f"{j.get('manufacturer','')}_{j.get('label',fn)}_{hashlib.sha1(rel.encode()).hexdigest()[:8]}").strip("_")
            md_rel = os.path.join("catalogs", "zwave", f"zwave_js_config_{version}", base_name + ".md")
            md_path = os.path.join(out_dir, md_rel)
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md)

            raw_rel = None
            if keep_raw_json:
                raw_rel = md_rel.replace(".md", ".raw.json")
                raw_path = os.path.join(out_dir, raw_rel)
                with open(raw_path, "wb") as f:
                    f.write(raw)

            rec = MetaRecord(
                id=hashlib.sha1(f"zwave|{version}|{rel}".encode("utf-8")).hexdigest(),
                source="zwave-js-config",
                protocol="zwave",
                kind="json",
                title=title,
                origin=f"@zwave-js/config@{version}:{rel}",
                saved_path=md_rel,
                raw_path=raw_rel,
                sha256=sha256_bytes(open(md_path, "rb").read()),
                retrieved_at=now_iso(),
                extra={"pkg_rel": rel},
            )
            write_meta(meta_path, rec)

            count += 1
            if count >= max_devices:
                return count

    return count


# -----------------------------
# Commands
# -----------------------------
def cmd_zigbee2mqtt_docs(args: argparse.Namespace) -> None:
    session = requests.Session()
    session.headers.update({"User-Agent": args.user_agent})

    out_dir = args.out
    ensure_dir(out_dir)
    meta_path = os.path.join(out_dir, "metadata.jsonl")

    base = "https://www.zigbee2mqtt.io/"
    sitemap = urljoin(base, "sitemap.xml")

    include = re.compile(args.include) if args.include else re.compile(r"/guide/|/advanced/|/faq|/configuration/|/devices/")
    exclude = re.compile(args.exclude) if args.exclude else re.compile(r"/blog/|/assets/|/img/|\.png$|\.jpg$|\.svg$|\.css$|\.js$")

    urls = parse_sitemap(session, sitemap, args.timeout, args.retries, args.delay)
    if not urls:
        # fallback crawl
        urls = crawl_site(
            session=session,
            start_url=base,
            timeout=args.timeout,
            retries=args.retries,
            delay=args.delay,
            max_pages=args.max_pages,
            same_domain_only=True,
            include_pat=include,
            exclude_pat=exclude,
        )
    # фильтры + уникализация
    uniq = []
    seen = set()
    for u in urls:
        u = normalize_url(u)
        if exclude and exclude.search(u):
            continue
        if include and not include.search(u):
            continue
        if u not in seen:
            uniq.append(u)
            seen.add(u)
    urls = uniq[: args.max_pages]

    saved = 0
    for i, url in enumerate(urls, start=1):
        r, data = fetch(session, url, args.timeout, args.retries, args.delay)
        if r is None or data is None:
            continue
        ct = r.headers.get("content-type") or ""
        saved_rel, raw_rel, sha, kind, title = save_doc_md_or_pdf(out_dir, url, ct, data, args.keep_raw_html)

        rec = MetaRecord(
            id=hashlib.sha1(f"z2m|{url}".encode("utf-8")).hexdigest(),
            source="zigbee2mqtt-docs",
            protocol="zigbee",
            kind=kind,
            title=title,
            origin=url,
            saved_path=saved_rel,
            raw_path=raw_rel,
            sha256=sha,
            retrieved_at=now_iso(),
            extra={"content_type": ct, "status_code": r.status_code},
        )
        write_meta(meta_path, rec)

        saved += 1
        if args.verbose:
            print(f"[{i}/{len(urls)}] saved {kind}: {url} -> {saved_rel}")

    print(f"zigbee2mqtt-docs: saved={saved} meta={meta_path}")


def cmd_zhc_catalog(args: argparse.Namespace) -> None:
    session = requests.Session()
    session.headers.update({"User-Agent": args.user_agent})

    out_dir = args.out
    ensure_dir(out_dir)
    meta_path = os.path.join(out_dir, "metadata.jsonl")

    zip_path = download_github_zip(
        session=session,
        owner="Koenkk",
        repo="zigbee-herdsman-converters",
        ref=args.ref,
        out_dir=out_dir,
        timeout=args.timeout,
        retries=args.retries,
        delay=args.delay,
    )
    extract_root = os.path.join(out_dir, "snapshots", "github_extracted", f"zhc_{args.ref}")
    repo_root = extract_zip(zip_path, extract_root)

    # Добавим лицензии/README как отдельные RAG docs (полезно для атрибуции)
    for name in ["LICENSE", "README.md", "CHANGELOG.md"]:
        p = os.path.join(repo_root, name)
        if os.path.isfile(p):
            raw = open(p, "rb").read()
            rel = os.path.join("catalogs", "zigbee", "zhc_meta", f"{name}.md")
            out_path = os.path.join(out_dir, rel)
            ensure_dir(os.path.dirname(out_path))
            with open(out_path, "wb") as f:
                f.write(raw if name.endswith(".md") else (raw.decode("utf-8", errors="ignore")).encode("utf-8"))
            write_meta(meta_path, MetaRecord(
                id=hashlib.sha1(f"zhc-meta|{args.ref}|{name}".encode()).hexdigest(),
                source="zhc",
                protocol="zigbee",
                kind="md",
                title=f"zigbee-herdsman-converters {name}",
                origin=f"Koenkk/zigbee-herdsman-converters@{args.ref}:{name}",
                saved_path=rel,
                raw_path=None,
                sha256=sha256_bytes(open(out_path, "rb").read()),
                retrieved_at=now_iso(),
                extra={"ref": args.ref},
            ))

    n = extract_zhc_cards(
        repo_root=repo_root,
        out_dir=out_dir,
        meta_path=meta_path,
        ref=args.ref,
        keep_raw=args.keep_raw,
        max_files=args.max_files,
    )
    print(f"zhc-catalog: extracted_cards={n} meta={meta_path}")


def cmd_zwave_config(args: argparse.Namespace) -> None:
    session = requests.Session()
    session.headers.update({"User-Agent": args.user_agent})

    out_dir = args.out
    ensure_dir(out_dir)
    meta_path = os.path.join(out_dir, "metadata.jsonl")

    pkg = "@zwave-js/config"
    tarball = npm_resolve_tarball(session, pkg, args.version, args.timeout, args.retries, args.delay)
    tgz_path = download_npm_tgz(
        session=session,
        tarball_url=tarball,
        out_dir=out_dir,
        timeout=args.timeout,
        retries=args.retries,
        delay=args.delay,
        name=f"zwave_js_config_{args.version}.tgz",
    )
    extract_root = os.path.join(out_dir, "snapshots", "npm_extracted", f"zwave_js_config_{args.version}")
    pkg_root = extract_tgz(tgz_path, extract_root)

    # LICENSE/README тоже сохраним
    for name in ["LICENSE", "README.md"]:
        p = os.path.join(pkg_root, name)
        if os.path.isfile(p):
            raw = open(p, "rb").read()
            rel = os.path.join("catalogs", "zwave", f"zwave_js_config_{args.version}", f"{name}.md")
            out_path = os.path.join(out_dir, rel)
            ensure_dir(os.path.dirname(out_path))
            with open(out_path, "wb") as f:
                f.write(raw if name.endswith(".md") else (raw.decode("utf-8", errors="ignore")).encode("utf-8"))
            write_meta(meta_path, MetaRecord(
                id=hashlib.sha1(f"zwave-meta|{args.version}|{name}".encode()).hexdigest(),
                source="zwave-js-config",
                protocol="zwave",
                kind="md",
                title=f"@zwave-js/config {name}",
                origin=f"@zwave-js/config@{args.version}:{name}",
                saved_path=rel,
                raw_path=None,
                sha256=sha256_bytes(open(out_path, "rb").read()),
                retrieved_at=now_iso(),
                extra={"version": args.version},
            ))

    n = extract_zwave_config(
        pkg_root=pkg_root,
        out_dir=out_dir,
        meta_path=meta_path,
        version=args.version,
        max_devices=args.max_devices,
        keep_raw_json=args.keep_raw,
    )
    print(f"zwave-config: extracted_devices={n} meta={meta_path}")


def cmd_all(args: argparse.Namespace) -> None:
    # прокидываем параметры в подкоманды
    class A:  # простая прокладка
        pass

    a = A()
    a.out = args.out
    a.user_agent = args.user_agent
    a.timeout = args.timeout
    a.retries = args.retries
    a.delay = args.delay
    a.verbose = args.verbose

    # docs
    a.max_pages = args.max_pages
    a.keep_raw_html = False
    a.include = None
    a.exclude = None
    cmd_zigbee2mqtt_docs(a)

    # zhc
    a.ref = args.zhc_ref
    a.keep_raw = args.keep_raw
    a.max_files = args.max_zhc_files
    cmd_zhc_catalog(a)

    # zwave
    a.version = args.zwave_version
    a.max_devices = args.max_devices
    a.keep_raw = args.keep_raw
    cmd_zwave_config(a)


def main() -> int:
    p = argparse.ArgumentParser(description="Build fixed RAG corpus from docs + device catalogs.")
    p.add_argument("--out", required=False, help="Output directory, e.g. data/kb (может быть указан после подкоманды)")
    p.add_argument("--timeout", type=int, default=25)
    p.add_argument("--retries", type=int, default=2)
    p.add_argument("--delay", type=float, default=0.3)
    p.add_argument("--user-agent", default="rag-corpus-builder/1.0")
    p.add_argument("--verbose", action="store_true")

    sub = p.add_subparsers(dest="cmd", required=True)

    s1 = sub.add_parser("zigbee2mqtt-docs", help="Download Zigbee2MQTT documentation (sitemap -> crawl fallback).")
    s1.add_argument("--out", default=None, help="Output directory, e.g. data/kb")
    s1.add_argument("--max-pages", type=int, default=600)
    s1.add_argument("--include", default=None, help="Regex include filter")
    s1.add_argument("--exclude", default=None, help="Regex exclude filter")
    s1.add_argument("--keep-raw-html", action="store_true")
    s1.set_defaults(func=cmd_zigbee2mqtt_docs)

    s2 = sub.add_parser("zhc-catalog", help="Snapshot zigbee-herdsman-converters and materialize device cards.")
    s2.add_argument("--out", default=None, help="Output directory, e.g. data/kb")
    s2.add_argument("--ref", required=True, help="Git ref/tag/commit, e.g. v26.10.0")
    s2.add_argument("--keep-raw", action="store_true", help="Save raw .js/.ts along with md")
    s2.add_argument("--max-files", type=int, default=4000, help="Limit number of device files")
    s2.set_defaults(func=cmd_zhc_catalog)

    s3 = sub.add_parser("zwave-config", help="Download @zwave-js/config and materialize device cards.")
    s3.add_argument("--out", default=None, help="Output directory, e.g. data/kb")
    s3.add_argument("--version", required=True, help="NPM version, e.g. 15.2.1")
    s3.add_argument("--max-devices", type=int, default=5000)
    s3.add_argument("--keep-raw", action="store_true", help="Save raw JSON alongside md")
    s3.set_defaults(func=cmd_zwave_config)

    s4 = sub.add_parser("all", help="Run docs + zhc + zwave in one go.")
    s4.add_argument("--out", default=None, help="Output directory, e.g. data/kb")
    s4.add_argument("--zhc-ref", required=True)
    s4.add_argument("--zwave-version", required=True)
    s4.add_argument("--max-pages", type=int, default=400)
    s4.add_argument("--max-devices", type=int, default=3000)
    s4.add_argument("--max-zhc-files", type=int, default=3000)
    s4.add_argument("--keep-raw", action="store_true")
    s4.set_defaults(func=cmd_all)

    args = p.parse_args()
    # --out может быть задан до подкоманды (родитель) или после (подпарсер)
    if getattr(args, "out", None) is None:
        p.error("the following arguments are required: --out")
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())