import gzip
import re
import zipfile
import json
from pathlib import Path

from bs4 import BeautifulSoup

# note: this code is gen from google gemini
EXPECTED_FILES = (
    "upwork_detailPageNew.wacz",
    "upwork_detailPageOld.wacz",
)


def existing_files(folder: Path) -> dict[str, Path]:
    return {
        filename: folder / filename
        for filename in EXPECTED_FILES
        if (folder / filename).is_file()
    }


def extract_html_responses(wacz_path: Path) -> list[str]:
    html_responses = []

    with zipfile.ZipFile(wacz_path) as archive:
        warc_names = [
            name
            for name in archive.namelist()
            if name.startswith("archive/")
            and (name.endswith(".warc") or name.endswith(".warc.gz"))
        ]
        if not warc_names:
            raise ValueError(f"No WARC files found inside {wacz_path.name}.")

        for warc_name in warc_names:
            data = archive.read(warc_name)
            if warc_name.endswith(".gz"):
                data = gzip.decompress(data)

            offset = 0
            while offset < len(data):
                while offset < len(data) and data[offset] in (10, 13):
                    offset += 1
                if offset >= len(data):
                    break

                if data.startswith(b"\r\n\r\n", offset):
                    header_end, separator_length = offset, 4
                else:
                    header_end = data.find(b"\r\n\r\n", offset)
                    separator_length = 4
                    if header_end == -1:
                        header_end = data.find(b"\n\n", offset)
                        separator_length = 2
                if header_end == -1:
                    raise ValueError(f"Invalid WARC header in {wacz_path.name}.")

                warc_headers = {}
                for line in data[offset:header_end].splitlines():
                    key, separator, value = line.partition(b":")
                    if separator:
                        warc_headers[key.strip().lower()] = value.strip()

                content_length = warc_headers.get(b"content-length")
                if content_length is None:
                    raise ValueError(f"WARC record has no Content-Length in {wacz_path.name}.")

                payload_start = header_end + separator_length
                payload_end = payload_start + int(content_length)
                if payload_end > len(data):
                    raise ValueError(f"Incomplete WARC record in {wacz_path.name}.")

                if warc_headers.get(b"warc-type") == b"response":
                    payload = data[payload_start:payload_end]
                    http_header_end = payload.find(b"\r\n\r\n")
                    http_separator_length = 4
                    if http_header_end == -1:
                        http_header_end = payload.find(b"\n\n")
                        http_separator_length = 2

                    if http_header_end != -1:
                        http_headers = payload[:http_header_end].lower()
                        if re.search(rb"content-type:\s*text/html\b", http_headers):
                            body_start = http_header_end + http_separator_length
                            charset = re.search(
                                rb"charset\s*=\s*['\"]?([a-z0-9._-]+)",
                                http_headers,
                            )
                            encoding = charset.group(1).decode("ascii") if charset else "utf-8"
                            html_responses.append(
                                payload[body_start:].decode(encoding, errors="replace")
                            )

                offset = payload_end

    return html_responses


def scrape_values(html_responses: list[str]) -> tuple[str | None, str | None]:
    best_values = (None, None)
    best_score = 0

    for html in html_responses:
        soup = BeautifulSoup(html, "html.parser")

        # 1. Scraping Invites Sent
        invites = None
        # Try classic HTML structure first
        for title in soup.select("span.title"):
            if title.get_text(" ", strip=True).casefold() == "invites sent:":
                value = title.find_next_sibling("div", class_="value")
                if value:
                    invites = value.get_text(" ", strip=True)
                break

        # If not found via classic HTML, check Nuxt __NUXT_DATA__
        if invites is None:
            script_tag = soup.find("script", id="__NUXT_DATA__")
            if script_tag:
                try:
                    data_json = json.loads(script_tag.string)
                    # Find dynamic dict referencing 'invitationsSent'
                    for item in data_json:
                        if isinstance(item, dict) and "invitationsSent" in item:
                            val_index = item["invitationsSent"]
                            if isinstance(val_index, int) and 0 <= val_index < len(data_json):
                                invites = str(data_json[val_index])
                                break
                except Exception:
                    pass

        # 2. Scraping Hire Rate
        hire_rate = None
        for div in soup.find_all("div"):
            text = div.string.strip() if div.string else ""
            match = re.search(r"(\d+(?:\.\d+)?%)\s*hire rate\b", text, re.IGNORECASE)
            if match:
                hire_rate = match.group(1)
                break

        # If not found in simple divs, check all text on page
        if hire_rate is None:
            match = re.search(r"(\d+(?:\.\d+)?%)\s*hire rate\b", soup.get_text(), re.IGNORECASE)
            if match:
                hire_rate = match.group(1)

        score = int(invites is not None) + int(hire_rate is not None)
        if score > best_score:
            best_values = invites, hire_rate
            best_score = score
        if score == 2:
            break

    return best_values


def main() -> None:
    try:
        folder = Path(__file__).resolve().parent
    except NameError:
        folder = Path.cwd()

    available = existing_files(folder)
    missing = [name for name in EXPECTED_FILES if name not in available]

    if missing:
        print("Please upload the missing file(s) to this folder:")
        for filename in missing:
            print(f"  - {filename}")
        return

    print("Choose which file to read:")
    for number, filename in enumerate(EXPECTED_FILES, start=1):
        print(f"  {number}. {filename}")

    while True:
        choice = input("Enter 1 or 2: ").strip()
        if choice in ("1", "2"):
            selected_name = EXPECTED_FILES[int(choice) - 1]
            break
        print("Invalid choice. Enter 1 or 2.")

    print(f"\nReading {selected_name}...")
    html_responses = extract_html_responses(available[selected_name])
    invites, hire_rate = scrape_values(html_responses)

    if invites is None and hire_rate is None:
        print("Neither requested value was found in the captured HTML.")
        return

    print(f"Invites sent: {invites if invites is not None else 'Not found'}")
    print(f"Hire rate: {hire_rate if hire_rate is not None else 'Not found'}")


if __name__ == "__main__":
    main()