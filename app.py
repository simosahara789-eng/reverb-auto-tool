import json
import re
import time
from typing import List, Optional

import requests
import streamlit as st
from playwright.sync_api import sync_playwright

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

st.set_page_config(page_title="Reverb Draft Tool", layout="centered")

if "api_key" not in st.session_state:
    st.session_state.api_key = None


def api_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key.strip()}",
        "Accept-Version": "3.0",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def normalize_ws(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def extract_listing_data(page, url: str) -> dict:
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    html = page.content()

    title = None
    try:
        h1 = page.locator("h1").first
        if h1.count() > 0:
            title = normalize_ws(h1.inner_text())
    except Exception:
        pass

    # Try JSON-LD first
    scripts = re.findall(
        r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>',
        html,
        flags=re.S | re.I,
    )
    parsed_ld = []
    for raw in scripts:
        try:
            parsed_ld.append(json.loads(raw.strip()))
        except Exception:
            continue

    description = None
    brand = None
    model = None
    price = None
    images: List[str] = []

    for item in parsed_ld:
        nodes = item if isinstance(item, list) else [item]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("@type") == "Product" or node.get("@type") == "WebPage":
                title = title or normalize_ws(node.get("name", ""))
                description = description or node.get("description")
                if isinstance(node.get("brand"), dict):
                    brand = brand or node["brand"].get("name")
                elif isinstance(node.get("brand"), str):
                    brand = brand or node.get("brand")
                model = model or node.get("model")
                image_field = node.get("image")
                if isinstance(image_field, list):
                    images.extend([x for x in image_field if isinstance(x, str)])
                elif isinstance(image_field, str):
                    images.append(image_field)
                offers = node.get("offers")
                if isinstance(offers, dict):
                    price = price or offers.get("price")

    # Fallback regexes from page source
    if not title:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", html, flags=re.S | re.I)
        if m:
            title = normalize_ws(re.sub(r"<[^>]+>", " ", m.group(1)))
    if not description:
        m = re.search(r'"description":"(.*?)"', html, flags=re.S)
        if m:
            description = m.group(1)
    if not brand:
        m = re.search(r'"make":"(.*?)"', html, flags=re.S)
        if m:
            brand = m.group(1)
    if not model:
        m = re.search(r'"model":"(.*?)"', html, flags=re.S)
        if m:
            model = m.group(1)
    if price is None:
        m = re.search(r'"amount":\s*([0-9.]+)', html)
        if m:
            price = m.group(1)
    extra_images = re.findall(r'"image_url":"(.*?)"', html, flags=re.S)
    images.extend(extra_images)

    description = (description or title or "").replace("\\n", "\n").replace('\\/','/').replace('\\"','"')
    description = normalize_ws(description)
    brand = normalize_ws((brand or "").replace('\\/','/'))
    model = normalize_ws((model or "").replace('\\/','/'))
    title = normalize_ws(title or model or brand or "Reverb Listing")

    if not brand and title:
        brand = title.split(" ")[0]
    if not model:
        model = title

    try:
        price_value = float(price)
    except Exception:
        raise ValueError("Could not extract price from the listing page")

    clean_images = []
    seen = set()
    for img in images:
        img = (img or "").replace('\\/','/').strip()
        if img and img not in seen:
            seen.add(img)
            clean_images.append(img)

    return {
        "title": title,
        "description": description,
        "brand": brand,
        "model": model,
        "price": price_value,
        "photos": clean_images[:10],
    }


def create_draft(api_key: str, shipping_profile_id: int, url: str, progress_slot) -> tuple[bool, str]:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=USER_AGENT, viewport={"width": 1400, "height": 1000})
        try:
            data = extract_listing_data(page, url)
        finally:
            browser.close()

    new_price = round(data["price"] * 0.5, 2)
    payload = {
        "title": data["title"],
        "description": data["description"] or data["title"],
        "make": data["brand"],
        "model": data["model"],
        "price": {
            "amount": f"{new_price:.2f}",
            "currency": "USD",
        },
        "shipping_profile_id": int(shipping_profile_id),
        "photos": data["photos"],
    }

    resp = requests.post(
        "https://api.reverb.com/api/listings",
        headers=api_headers(api_key),
        json=payload,
        timeout=60,
    )

    if resp.status_code in (200, 201):
        return True, data["title"]
    return False, f"{data['title']} | {resp.status_code} | {resp.text}"


st.title("Reverb Draft Tool")

if st.session_state.api_key is None:
    st.subheader("Step 1")
    api_key = st.text_input("Enter Reverb API Key", type="password")
    if st.button("Connect"):
        st.session_state.api_key = api_key.strip()
        st.rerun()
else:
    st.subheader("Step 2")
    shipping_profile_id = st.text_input("Shipping Profile ID")
    links = st.text_area("Paste sold listing URLs (one per line)")
    st.caption("Discount is fixed at 50%.")

    if st.button("Create Draft Listings"):
        link_list = [x.strip() for x in links.splitlines() if x.strip()]

        if not shipping_profile_id.strip():
            st.error("Please enter a Shipping Profile ID.")
        elif not link_list:
            st.error("Please paste at least one listing URL.")
        else:
            success = 0
            status_box = st.empty()
            for idx, link in enumerate(link_list, start=1):
                status_box.info(f"Processing {idx}/{len(link_list)}")
                try:
                    ok, message = create_draft(st.session_state.api_key, int(shipping_profile_id), link, status_box)
                    if ok:
                        success += 1
                        st.success(f"Draft created: {message}")
                    else:
                        st.error(message)
                except Exception as e:
                    st.error(f"Failed: {link} | {e}")
                time.sleep(1)
            st.success(f"Done. {success} draft(s) created.")
