"""Persist report parts before submission. Ambiguous QQ responses are not negative receipts."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
from pathlib import Path
import re
import tempfile

from .report_files import pdf_name, upload_pdf
from .tasks import commit_in_thread, TaskStore, Ticket

_LOG = logging.getLogger(__name__)


def split_text(body: str, limit: int = 3000) -> list[str]:
    """Keep tables intact at line boundaries where possible, with no truncation."""
    parts = []
    while len(body) > limit:
        stop = body.rfind("\n", 0, limit)
        end = stop + 1 if stop >= limit // 3 else limit
        parts.append(body[:end])
        body = body[end:]
    if body:
        parts.append(body)
    return parts


def _image(page):
    return {"type": "image", "data": {"file": "base64://" + base64.b64encode(page).decode("ascii")}}


def _id(data):
    mid = str(data.get("message_id", ""))
    return mid if mid.removeprefix("-").isdigit() and mid != "0" else None


def _image_digests(segments):
    """Extract only unambiguous MD5 filenames; other QQ image identifiers are opaque."""
    files = []
    for segment in segments:
        if not isinstance(segment, dict) or segment.get('type') != 'image':
            continue
        data = segment.get('data')
        name = data.get('file') if isinstance(data, dict) else None
        match = re.fullmatch(r'(?:.*/)?([0-9a-fA-F]{32})(?:\.[^./?#]+)?', name) if isinstance(name, str) else None
        files.append(match.group(1).lower() if match else None)
    return files


def _save(folder, data):
    digest = hashlib.sha256(data).hexdigest()
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(path, folder / digest)
        finally:
            path.unlink(missing_ok=True)
    return digest


class Publication:
    def __init__(self, store: TaskStore, ticket: Ticket, exchange_id, group_action, bridge, bind_exchange):
        self.store, self.ticket = store, ticket
        self.group_action, self.bridge, self.bind_exchange = group_action, bridge, bind_exchange
        self.exchange_id = exchange_id
        self.folder = store.root / 'pages' / str(ticket.id)
        self.accepted_only = False
        self._fresh = {}

    def images(self, pages, overview=None):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not pages:
            raise ValueError("报告没有可发送的页面")
        digests = [_save(self.folder, page) for page in pages]
        # Only this publication may use its just-written bytes. Resumes verify the files.
        self._fresh = dict(zip(digests, pages))
        return {'pages': digests, 'overview': _save(self.folder, overview) if overview else None}

    def pdf(self, data):
        if not data.startswith(b"%PDF-"):
            raise ValueError("无效的 PDF 报告")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = _save(self.folder, data)
        self._fresh = {digest: data}
        return {"pdf": digest}

    def pdf_from_images(self, manifest):
        from .report_files import images_to_pdf
        return {**self.pdf(images_to_pdf([self._read(d) for d in manifest["pages"]])),
                "pdf_title": manifest.get("pdf_title", "")}

    def for_resend(self, manifest, limit, byte_limit):
        pages = manifest["pages"]
        if len(pages) > limit or sum(len(self._read(d)) for d in pages) > byte_limit:
            return self.pdf_from_images(manifest)
        return {"pages": pages, "single": True, **({"pdf_title": manifest["pdf_title"]} if "pdf_title" in manifest else {})}

    def _read(self, digest):
        if len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError("报告索引损坏")
        if digest in self._fresh:
            return self._fresh[digest]
        data = (self.folder / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("报告文件校验失败")
        return data

    def _get(self, slot):
        return self.store.delivery(self.ticket, slot)

    def first_page_rejected(self, page_count):
        first = self._get('pair-0' if page_count == 1 else 'page-0')
        return first is not None and first['state'] == 'rejected'

    async def _record(self, slot, state, mid=None):
        await commit_in_thread(self.store.sent, self.ticket, slot, state, mid)
        if state == 'accepted':
            self.accepted_only = True

    def _mine(self, item):
        return (isinstance(item, dict) and str(item.get('group_id')) == self.store.group
                and isinstance(item.get("sender"), dict)
                and str(item['sender'].get("user_id")) == self.store.account
                and isinstance(item.get("message"), list))

    async def _find(self, stamp, text, pages, *, filename=None, file_id=None):
        ok, data = await self.bridge('get_group_msg_history',
                                     {'group_id': int(self.store.group), 'count': 50}, timeout=6)
        if not ok or not isinstance(data.get('messages'), list):
            return None
        # OneBot image file names commonly contain an MD5. Only use an exact match as evidence.
        digests = [hashlib.md5(page, usedforsecurity=False).hexdigest() for page in pages]
        found = set()
        for item in data['messages']:
            # The PDF filename identifies the task and generation.
            # Allow for clock skew only for this unique identity.
            if (not self._mine(item) or type(item.get('time')) not in (int, float)
                    or not (stamp - (60 if filename else 2) <= item['time'] <= stamp + 180)
                    or not _id(item)):
                continue
            segs = [s for s in item['message'] if isinstance(s, dict) and isinstance(s.get('data'), dict)]
            if filename:
                for segment in segs:
                    if segment.get("type") != "file":
                        continue
                    data = segment["data"]
                    if filename in (data.get("name"), data.get("file"), data.get("file_name")) or (
                            file_id and str(data.get("file_id", "")) == str(file_id)):
                        found.add(_id(item))
            elif text:
                if ''.join(str(s['data'].get('text', '')) for s in segs if s.get('type') == 'text') == text:
                    found.add(_id(item))
            elif digests:
                files = _image_digests(segs)
                if files == digests:
                    found.add(_id(item))
        return found.pop() if len(found) == 1 else None

    async def verify_receipt(self):
        """Read-only bridge operations. Never submit, recall or change the report."""
        saved = self.store.report(self.ticket)
        manifest = (saved or {}).get('manifest') or {}
        if manifest.get("pdf"):
            parts = [("pdf", "", ())]
        elif manifest.get("single") and manifest.get("pages"):
            parts = [("images", "", manifest["pages"])]
        elif manifest.get("text"):
            n = len(manifest["text"])
            parts = [(f"text-{i}", (f"T{self.ticket.id} · {i}/{n}\n" if n > 1 else "") + text, ())
                     for i, text in enumerate(manifest["text"], 1)]
        else:
            return False
        receipts = {}
        for slot, text, page_ids in parts:
            row = self._get(slot)
            if not row or row['state'] not in ('confirmed', 'accepted', 'sending'):
                return False
            if row['state'] == 'confirmed':
                continue
            mid = row['message_id']
            if slot == 'pdf':
                match = await self._find(row['stamp'], '', (), filename=pdf_name(
                    manifest['pdf'], self.ticket, title=manifest.get("pdf_title")))
            elif mid and page_ids:
                ok, item = await self.bridge('get_msg', {'message_id': int(mid)}, timeout=5)
                if not ok or not self._mine(item) or _id(item) != mid:
                    return False
                expected = await asyncio.to_thread(self._page_digests, page_ids)
                match = mid if _image_digests(item['message']) == expected else None
            else:
                pages = await asyncio.to_thread(lambda: [self._read(d) for d in page_ids])
                match = await self._find(row['stamp'], text, pages)
            if not match or (mid and mid != match) or not self.store.available_receipt(self.ticket,match,slot):
                return False
            receipts[slot] = match
        return await commit_in_thread(self.store.confirm_receipts, self.ticket, receipts)

    def _page_digests(self, page_ids):
        return [hashlib.md5(self._read(d), usedforsecurity=False).hexdigest() for d in page_ids]

    async def _reconcile(self, slot, stamp, text, pages):
        mid = await self._find(stamp, text, pages)
        if mid and self.store.available_receipt(self.ticket,mid,slot):
            await self._record(slot, 'confirmed', mid)
            await self.bind_exchange(mid, self.exchange_id)
            return True
        return None

    async def part(self, slot, *, text='', pages=()):
        last = self._get(slot)
        if last:
            if last['state'] in ('accepted','confirmed'):
                self.accepted_only |= last['state'] == 'accepted'
                return True
            if last['state'] == 'sending':
                return await self._reconcile(slot, last['stamp'], text, pages)
        segments = [{"type": "text", "data": {"text": text}}] if text else [_image(p) for p in pages]
        await self._record(slot, 'sending')
        sent, data = await self.group_action('send_group_msg', {'message': segments},
                                             exchange_id=self.exchange_id, timeout=45 if pages else 15)
        if sent is None:
            return await self._reconcile(slot, self._get(slot)['stamp'], text, pages)
        if not sent:
            await self._record(slot, 'rejected')
            return False
        mid = _id(data)
        if not pages:
            await self._record(slot, 'confirmed' if mid else 'accepted', mid)
            return True
        if mid:
            ok, item = await self.bridge('get_msg', {'message_id': int(mid)}, timeout=5)
            if ok and _id(item) == mid and self._mine(item):
                count = sum(isinstance(s,dict) and s.get('type') == 'image' for s in item['message'])
                if count == len(pages):
                    files = _image_digests(item['message'])
                    expected = [hashlib.md5(page, usedforsecurity=False).hexdigest() for page in pages]
                    if all(files) and files != expected:
                        # QQ may transcode an image. A digest mismatch is inconclusive,
                        # so keep the sending state and never blindly resend or recall.
                        return None
                    await self._record(slot, 'confirmed' if files == expected else 'accepted', mid)
                    return True
                # A partial set lacks page identities. Replace it only after successful recall.
                recalled, _ = await self.bridge('delete_msg', {'message_id': int(mid)}, timeout=5)
                if recalled:
                    await self._record(slot, 'rejected')
                    return False
                return None
        await self._record(slot, 'accepted', mid)
        return True

    async def _send_pdf(self, digest, title=None):
        last = self._get("pdf")
        if last and last["state"] in ("accepted", "confirmed"):
            self.accepted_only |= last["state"] == "accepted"
            return True
        sent, data = None, {}
        if not last or last["state"] == "rejected":
            pdf = await asyncio.to_thread(self._read, digest)
            await self._record("pdf", "sending")
            try:
                sent, data = await upload_pdf(self.group_action, pdf, self.exchange_id, ticket=self.ticket, title=title)
            except OSError as exc:
                _LOG.warning("T%s PDF staging failed (%s)", self.ticket.id, type(exc).__name__)
                sent = False
            if sent is False:
                await self._record("pdf", "rejected")
                return False
            if sent and (mid := _id(data)):
                await self._record("pdf", "confirmed", mid)
                return True
        # LuckyLillia normally returns a file_id only. A lost response never justifies a second upload.
        mid = await self._find(self._get("pdf")["stamp"], "", (), filename=pdf_name(digest, self.ticket, title=title),
                               file_id=data.get("file_id"))
        if mid and self.store.available_receipt(self.ticket,mid,"pdf"):
            await self._record("pdf", "confirmed", mid)
            await self.bind_exchange(mid, self.exchange_id)
            return True
        if sent:
            await self._record("pdf", "accepted")
        return sent

    async def forward(self, manifest):
        last = self._get('forward')
        if last:
            if last['state'] == 'sending':
                return None
            if last['state'] == 'cleanup_pending':
                return await self._cleanup_forward()
            if last['state'] == 'rejected':
                return False
            if last['state'] in ('confirmed','accepted'):
                self.accepted_only |= last['state'] == 'accepted'
                return True
        previous_overview = self._get('overview')
        if previous_overview and previous_overview['state'] == 'sending':
            header = await self.part('overview', pages=[self._read(manifest['overview'])])
            if header is None:
                return None
        nodes = []
        for digest in manifest['pages']:
            page = await asyncio.to_thread(self._read, digest)
            ok, data = await self.bridge("send_private_msg", {
                "user_id": int(self.store.account), "message": [_image(page)]}, timeout=45)
            mid = _id(data)
            if not ok or not mid or any(n['data']['id'] == mid for n in nodes):
                await self._record('forward', 'cleanup_pending')
                return await self._cleanup_forward()
            nodes.append({"type": "node", "data": {"id": mid}})
        header = await self.part('overview', pages=[self._read(manifest['overview'])])
        if header is None:
            return None
        if header is False:
            await self._record('forward','rejected')
            return False
        await self._record('forward','sending')
        delivered, data = await self.group_action("send_group_forward_msg", {
            "messages": nodes, "source": "卫戍协议详细报告", "summary": f"T{self.ticket.id} · 共 {len(nodes)} 页",
        }, timeout=120, exchange_id=self.exchange_id)
        if delivered is None:
            return None
        mid = _id(data)
        if delivered:
            if data.get('forward_id'):
                ok, result = await self.bridge('get_forward_msg', {'message_id': str(data['forward_id'])}, timeout=30)
                if ok and isinstance(result.get('messages'),list):
                    count = sum(isinstance(row,dict) and isinstance(row.get("content"), list) and
                                any(isinstance(s, dict) and s.get('type')=='image' for s in row['content'])
                                for row in result['messages'])
                    if count == len(nodes):
                        await self._record('forward','confirmed',mid)
                        return True
                    if not mid or not (await self.bridge('delete_msg', {'message_id':int(mid)},timeout=5))[0]:
                        return None
                    delivered = False
            if delivered:
                await self._record('forward','accepted',mid)
                return True
        await self._record('forward', 'cleanup_pending')
        return await self._cleanup_forward()

    async def _cleanup_forward(self):
        """Do not fall back while a previously sent overview cannot be recalled."""
        overview = self._get('overview')
        if overview and overview['state'] in ('accepted', 'confirmed'):
            if not overview['message_id']:
                return None
            removed, _ = await self.bridge('delete_msg', {'message_id':int(overview['message_id'])}, timeout=5)
            if removed is not True:
                return None
            await self._record('overview', 'rejected')
        await self._record('forward','rejected')
        return False

    async def send(self, manifest):
        if "pdf" in manifest:
            return await self._send_pdf(manifest["pdf"], manifest.get("pdf_title")), "PDF 群文件"
        if manifest.get("single"):
            previous = self._get("images")
            if previous and previous["state"] == "rejected":
                return False, "图片消息"
            pages = [self._read(d) for d in manifest["pages"]]
            return await self.part("images", pages=pages), "图片消息"
        if 'text' in manifest:
            parts = manifest['text']
            for idx, text in enumerate(parts, 1):
                title = f"T{self.ticket.id} · {idx}/{len(parts)}\n" if len(parts) > 1 else ""
                result = await self.part(f'text-{idx}', text=title + text)
                if result is not True:
                    return result, f"文字第 {idx}/{len(parts)} 段"
            return True, ''
        # Resume older in-flight image batches with their original outbox slots.
        if manifest['overview']:
            result = await self.forward(manifest)
            if result is not False:
                return result, '合并转发'
        n = len(manifest['pages'])
        if 2 < n <= 6:
            last = self._get('multi')
            if not last or last['state'] != 'rejected':
                pages = [self._read(d) for d in manifest['pages']]
                result = await self.part('multi', pages=pages)
                if result is not False:
                    return result, f"第 1–{n} 页"
        for offset in range(0, n, 2):
            pages = [self._read(d) for d in manifest['pages'][offset:offset+2]]
            slot = f'pair-{offset}'
            last = self._get(slot)
            result = False if last and last['state']=='rejected' and len(pages)>1 else await self.part(slot, pages=pages)
            if result is False and len(pages)>1:
                for j,page in enumerate(pages):
                    result = await self.part(f'page-{offset+j}', pages=[page])
                    if result is not True:
                        return result, f'第 {offset+j+1}/{n} 页'
            if result is not True:
                return result, f'第 {offset+1}–{offset+len(pages)} 页'
        return True, ''
