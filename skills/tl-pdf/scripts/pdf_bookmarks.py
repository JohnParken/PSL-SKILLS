"""Bounded PDF outline traversal over an already-open pdfplumber document."""

from __future__ import annotations

from typing import Any

from pdf_locator import _clean_text, _truncate_utf8
from pdf_paging import MAX_PAGES


MAX_BOOKMARKS = 256
MAX_BOOKMARK_DEPTH = 24
MAX_BOOKMARK_TITLE_BYTES = 512
MAX_BOOKMARK_TITLE_CHARACTERS = 256
MAX_BOOKMARK_ALIAS_BYTES = 256
MAX_BOOKMARK_NAMED_DESTINATIONS = 256
MAX_BOOKMARK_NAME_TREE_NODES = 256
MAX_BOOKMARK_REFERENCE_CHAIN = 32
MAX_BOOKMARK_DEREFERENCES = 8_192
MAX_BOOKMARK_DESTINATION_ALIASES = 8


def read_bookmarks(document: Any) -> tuple[list[dict], list[str]]:
    """Read bounded PDFMiner outlines without following external actions."""
    blocks: list[dict] = []
    issues: set[str] = set()

    try:
        from pdfminer.pdftypes import PDFObjRef
        from pdfminer.psparser import PSLiteral, literal_name
        from pdfminer.utils import decode_text

        pdf_document = document.doc
        pages = document.pages
        page_count = len(pages)
        if not 1 <= page_count <= MAX_PAGES:
            return [], ["bookmark_limit" if page_count > MAX_PAGES else "bookmark_unreadable"]

        page_numbers: dict[int, int] = {}
        for page_number, page in enumerate(pages, start=1):
            page_id = getattr(getattr(page, "page_obj", None), "pageid", None)
            if type(page_id) is int:
                page_numbers[page_id] = page_number
            else:
                issues.add("bookmark_unreadable")

        dereferences = 0

        def dereference(value: Any) -> tuple[Any, str | None, tuple[int, ...]]:
            """Resolve only a short, cycle-checked chain of indirect references."""
            nonlocal dereferences
            seen: set[int] = set()
            chain: list[int] = []
            while isinstance(value, PDFObjRef):
                object_id = getattr(value, "objid", None)
                if type(object_id) is not int or object_id <= 0 or object_id in seen:
                    return None, "bookmark_unreadable", tuple(chain)
                if len(chain) >= MAX_BOOKMARK_REFERENCE_CHAIN or dereferences >= MAX_BOOKMARK_DEREFERENCES:
                    return None, "bookmark_limit", tuple(chain)
                seen.add(object_id)
                chain.append(object_id)
                dereferences += 1
                try:
                    value = value.resolve()
                except MemoryError:
                    raise
                except Exception:
                    return None, "bookmark_unreadable", tuple(chain)
            return value, None, tuple(chain)

        def pdf_name(value: Any) -> str | None:
            if isinstance(value, PSLiteral):
                return literal_name(value)
            if isinstance(value, str):
                return value
            return None

        def decode_pdf_string(value: bytes, *, truncated: bool = False) -> str:
            if value.startswith(b"\xef\xbb\xbf"):
                return value.decode("utf-8-sig", errors="ignore" if truncated else "strict")
            if value.startswith(b"\xfe\xff"):
                return value[2:].decode("utf-16-be")
            return decode_text(value)

        def normalized_destination_name(value: Any) -> tuple[str | None, str | None]:
            value, problem, _ = dereference(value)
            if problem:
                return None, problem
            if isinstance(value, PSLiteral):
                name = literal_name(value)
            elif isinstance(value, bytes):
                if len(value) > MAX_BOOKMARK_ALIAS_BYTES:
                    return None, "bookmark_limit"
                name = decode_pdf_string(value)
            elif isinstance(value, str):
                name = value
            else:
                return None, "bookmark_unreadable"
            if not name:
                return None, "bookmark_unreadable"
            if len(name.encode("utf-8")) > MAX_BOOKMARK_ALIAS_BYTES:
                return None, "bookmark_limit"
            return name, None

        catalog, problem, _ = dereference(pdf_document.catalog)
        if problem or not isinstance(catalog, dict):
            return [], [problem or "bookmark_unreadable"]
        if "Outlines" not in catalog:
            return [], sorted(issues)
        outline_root, problem, _ = dereference(catalog["Outlines"])
        if problem or not isinstance(outline_root, dict):
            return [], sorted(issues | {problem or "bookmark_unreadable"})

        named_destinations: dict[str, Any] | None = None

        def collect_named_destinations() -> dict[str, Any]:
            """Read old dictionaries and name trees within fixed node budgets."""
            nonlocal named_destinations
            if named_destinations is not None:
                return named_destinations

            tree_destinations: dict[str, Any] = {}
            legacy_destinations: dict[str, Any] = {}

            def add_destination(target: dict[str, Any], key: Any, value: Any) -> bool:
                name, name_problem = normalized_destination_name(key)
                if name_problem:
                    issues.add(name_problem)
                    return True
                assert name is not None
                if name in target:
                    issues.add("bookmark_unreadable")
                    return True
                if len(tree_destinations) + len(legacy_destinations) >= MAX_BOOKMARK_NAMED_DESTINATIONS:
                    issues.add("bookmark_limit")
                    return False
                target[name] = value
                return True

            names_root = None
            if "Names" in catalog:
                names, names_problem, _ = dereference(catalog["Names"])
                if names_problem:
                    issues.add(names_problem)
                elif isinstance(names, dict):
                    names_root = names.get("Dests")
                else:
                    issues.add("bookmark_unreadable")

            if names_root is not None:
                tree_stack: list[tuple[Any, int]] = [(names_root, 0)]
                visited_tree_ids: set[int] = set()
                visited_direct_nodes: set[int] = set()
                tree_nodes = 0
                while tree_stack:
                    raw_node, depth = tree_stack.pop()
                    if depth >= MAX_BOOKMARK_DEPTH:
                        issues.add("bookmark_limit")
                        continue
                    node, node_problem, reference_ids = dereference(raw_node)
                    if node_problem:
                        issues.add(node_problem)
                        continue
                    repeated = any(object_id in visited_tree_ids for object_id in reference_ids)
                    if repeated or (not reference_ids and id(node) in visited_direct_nodes):
                        issues.add("bookmark_unreadable")
                        continue
                    visited_tree_ids.update(reference_ids)
                    if not reference_ids:
                        visited_direct_nodes.add(id(node))
                    tree_nodes += 1
                    if tree_nodes > MAX_BOOKMARK_NAME_TREE_NODES:
                        issues.add("bookmark_limit")
                        break
                    if not isinstance(node, dict):
                        issues.add("bookmark_unreadable")
                        continue
                    if "Names" in node:
                        pairs, pairs_problem, _ = dereference(node["Names"])
                        if pairs_problem:
                            issues.add(pairs_problem)
                            continue
                        if not isinstance(pairs, (list, tuple)):
                            issues.add("bookmark_unreadable")
                            continue
                        if len(pairs) % 2:
                            issues.add("bookmark_unreadable")
                        pair_count = min(len(pairs) // 2, MAX_BOOKMARK_NAMED_DESTINATIONS)
                        if len(pairs) // 2 > pair_count:
                            issues.add("bookmark_limit")
                        for pair_index in range(pair_count):
                            if not add_destination(
                                tree_destinations,
                                pairs[2 * pair_index],
                                pairs[2 * pair_index + 1],
                            ):
                                break
                    elif "Kids" in node:
                        kids, kids_problem, _ = dereference(node["Kids"])
                        if kids_problem:
                            issues.add(kids_problem)
                            continue
                        if not isinstance(kids, (list, tuple)):
                            issues.add("bookmark_unreadable")
                            continue
                        kid_count = min(len(kids), MAX_BOOKMARK_NAME_TREE_NODES)
                        if len(kids) > kid_count:
                            issues.add("bookmark_limit")
                        for child in reversed(kids[:kid_count]):
                            tree_stack.append((child, depth + 1))
                    else:
                        issues.add("bookmark_unreadable")

            if "Dests" in catalog:
                legacy, legacy_problem, _ = dereference(catalog["Dests"])
                if legacy_problem:
                    issues.add(legacy_problem)
                elif isinstance(legacy, dict):
                    for index, (key, value) in enumerate(legacy.items()):
                        if index >= MAX_BOOKMARK_NAMED_DESTINATIONS:
                            issues.add("bookmark_limit")
                            break
                        if len(tree_destinations) + len(legacy_destinations) >= MAX_BOOKMARK_NAMED_DESTINATIONS:
                            issues.add("bookmark_limit")
                            break
                        if not add_destination(legacy_destinations, key, value):
                            break
                else:
                    issues.add("bookmark_unreadable")

            # The PDF 1.2 name tree takes precedence over the deprecated dictionary.
            named_destinations = {**legacy_destinations, **tree_destinations}
            return named_destinations

        def destination_page(raw_destination: Any) -> tuple[int | None, str | None]:
            aliases: set[str] = set()
            wrappers = 0
            destination = raw_destination
            while True:
                destination, destination_problem, _ = dereference(destination)
                if destination_problem:
                    return None, destination_problem
                if isinstance(destination, dict) and "D" in destination:
                    wrappers += 1
                    if wrappers > MAX_BOOKMARK_DESTINATION_ALIASES:
                        return None, "bookmark_limit"
                    destination = destination["D"]
                    continue
                if isinstance(destination, (list, tuple)):
                    if len(destination) < 2:
                        return None, "bookmark_unreadable"
                    if len(destination) > 64:
                        return None, "bookmark_limit"
                    page_reference = destination[0]
                    page_id = getattr(page_reference, "objid", None)
                    if type(page_id) is not int:
                        page_id = getattr(page_reference, "pageid", None)
                    if type(page_id) is not int or page_id not in page_numbers:
                        return None, "bookmark_unreadable"
                    return page_numbers[page_id], None

                alias, alias_problem = normalized_destination_name(destination)
                if alias_problem:
                    return None, alias_problem
                assert alias is not None
                if alias in aliases:
                    return None, "bookmark_unreadable"
                if len(aliases) >= MAX_BOOKMARK_DESTINATION_ALIASES:
                    return None, "bookmark_limit"
                aliases.add(alias)
                destinations = collect_named_destinations()
                if alias not in destinations:
                    return None, "bookmark_unreadable"
                destination = destinations[alias]

        first = outline_root.get("First")
        if first is None:
            return [], sorted(issues)

        # A stack of sibling cursors produces depth-first outline order without
        # recursing through the PDF's potentially cyclic /First and /Next links.
        stack: list[tuple[Any, int]] = [(first, 0)]
        visited_outline_ids: set[int] = set()
        visited_direct_nodes: set[int] = set()
        outline_nodes = 0
        while stack:
            raw_node, level = stack[-1]
            if raw_node is None:
                stack.pop()
                continue

            node, node_problem, reference_ids = dereference(raw_node)
            if node_problem:
                issues.add(node_problem)
                stack.pop()
                continue
            repeated = any(object_id in visited_outline_ids for object_id in reference_ids)
            if repeated or (not reference_ids and id(node) in visited_direct_nodes):
                issues.add("bookmark_unreadable")
                stack.pop()
                continue
            visited_outline_ids.update(reference_ids)
            if not reference_ids:
                visited_direct_nodes.add(id(node))
            outline_nodes += 1
            if outline_nodes > MAX_BOOKMARKS:
                issues.add("bookmark_limit")
                break
            if not isinstance(node, dict):
                issues.add("bookmark_unreadable")
                stack.pop()
                continue

            stack[-1] = (node.get("Next"), level)
            title_value, title_problem, _ = dereference(node.get("Title"))
            if title_problem:
                issues.add(title_problem)
                title = ""
            elif isinstance(title_value, bytes):
                truncated = len(title_value) > MAX_BOOKMARK_TITLE_BYTES
                if truncated:
                    title_value = title_value[:MAX_BOOKMARK_TITLE_BYTES]
                    issues.add("bookmark_limit")
                try:
                    title = _clean_text(
                        decode_pdf_string(title_value, truncated=truncated),
                        MAX_BOOKMARK_TITLE_CHARACTERS,
                    )
                    if len(title.encode("utf-8")) > MAX_BOOKMARK_TITLE_BYTES:
                        title = _truncate_utf8(title, MAX_BOOKMARK_TITLE_BYTES)
                        issues.add("bookmark_limit")
                except MemoryError:
                    raise
                except Exception:
                    title = ""
                    issues.add("bookmark_unreadable")
            else:
                title = ""
            if not title:
                issues.add("bookmark_unreadable")
            else:
                heading = {"title": title, "source": "bookmark", "level": level}
                raw_destination = None
                has_destination = False
                if "Dest" in node:
                    raw_destination = node["Dest"]
                    has_destination = True
                elif "A" in node:
                    action, action_problem, _ = dereference(node["A"])
                    if action_problem:
                        issues.add(action_problem)
                    elif isinstance(action, dict):
                        action_type, action_type_problem, _ = dereference(action.get("S"))
                        if action_type_problem:
                            issues.add(action_type_problem)
                        elif pdf_name(action_type) == "GoTo":
                            raw_destination = action.get("D")
                            has_destination = True
                        # URI, GoToR, and other actions are never followed.
                    else:
                        issues.add("bookmark_unreadable")
                if has_destination:
                    target_page, target_problem = destination_page(raw_destination)
                    if target_page is not None:
                        heading["target_page"] = target_page
                    elif target_problem:
                        issues.add(target_problem)
                blocks.append({"heading": heading})

            child = node.get("First")
            if child is not None:
                if level + 1 >= MAX_BOOKMARK_DEPTH:
                    issues.add("bookmark_limit")
                else:
                    stack.append((child, level + 1))

    except MemoryError:
        raise
    except Exception:
        issues.add("bookmark_unreadable")

    return blocks, sorted(issues)
