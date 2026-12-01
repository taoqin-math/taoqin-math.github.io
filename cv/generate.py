"""Build the CV from the public website. Usage: python cv/generate.py --output cv.tex."""
import argparse
from datetime import date, datetime
from pathlib import Path
import re
from urllib.parse import quote, urljoin, urlsplit

from lxml import html


HERE = Path(__file__).resolve().parent
SPECIAL = str.maketrans({
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%", "&": r"\&",
    "#": r"\#", "_": r"\_", "$": r"\$", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
})


def flat(value):
    return " ".join(value.split())


def tex(value):
    return flat(value).translate(SPECIAL)


def text(node):
    return flat(node.text_content()) if node is not None else ""


def tagged(node, name):
    return node.find(f'.//*[@data-cv="{name}"]')


def by_class(node, name):
    return node.xpath(".//*[contains(concat(' ', normalize-space(@class), ' '), $name)]",
                      name=f" {name} ")


def field(node, name):
    nodes = by_class(node, name)
    return text(nodes[0]) if nodes else ""


def link(url, label, base):
    """Accept ordinary public URLs; neutralise TeX metacharacters in URL arguments."""
    url = urljoin(base, url)
    if urlsplit(url).scheme not in {"http", "https", "mailto"}:
        return label
    url = quote(url, safe=":/?#[]@&=+$,;%-._").replace("~", "%7E")
    url = re.sub(r"([%&#_$])", r"\\\1", url)
    return rf"\href{{{url}}}{{{label}}}"


def rich(node, base):
    """Preserve link text and emphasis without interpreting HTML text as TeX."""
    if node is None:
        return ""
    # Preserve whitespace at inline boundaries, unlike tex(), which trims it.
    parts = [(node.text or "").translate(SPECIAL)]
    for child in node:
        label = rich(child, base)
        if child.tag == "a":
            label = link(child.get("href", ""), label, base)
        elif child.tag in ("em", "i"):
            label = rf"\emph{{{label}}}"
        elif child.tag == "br":
            label = " "
        parts += [label, (child.tail or "").translate(SPECIAL)]
    return flat("".join(parts))


def command(name, *args):
    return "\\" + name + "".join("{" + a + "}" for a in args)


def section(label, lines):
    return "\n".join([command("cvsection", tex(label)), *lines]) if lines else ""


def lists(page):
    result = {}
    for ul in page.xpath("//main//ul"):
        heading = ul.xpath("preceding-sibling::*[self::h2 or self::h3][1]")
        if heading:
            result[text(heading[0]).casefold()] = ul.findall("./li")
    return result


def page_at(root, filename):
    doc = html.fromstring((root / filename).read_text(encoding="utf-8"),
                          parser=html.HTMLParser(remove_comments=True))
    for hidden in doc.xpath("//script|//style|//template|//*[@hidden or @aria-hidden='true']"):
        if hidden.getparent() is not None:
            hidden.drop_tree()
    for node in doc.xpath("//*[@style]"):
        if re.search(r"(?:^|;)\s*(display\s*:\s*none|visibility\s*:\s*hidden)\b", node.get("style"), re.I):
            node.drop_tree()
    return doc


def profile(home, research, research_lists, base):
    name = field(home, "profile-name")
    email = re.sub(r"\s*\[at\]\s*", "@", field(home, "email"))
    email = re.sub(r"\s*\[dot\]\s*", ".", email)
    contacts = [link("mailto:" + email, tex(email), base), link(base, tex(urlsplit(base).netloc), base)]
    orcid = research.xpath('//div[contains(@class,"research-profiles")]//a[contains(@href,"orcid.org/")]/@href')
    if orcid:
        contacts.append(link(orcid[0], "ORCID " + tex(orcid[0].rstrip("/").split("/")[-1]), base))
    arxiv = research.xpath('//div[contains(@class,"research-profiles")]//a[contains(@href,"arxiv.org/a/")]/@href')
    if arxiv:
        contacts.append(link(arxiv[0], "arXiv", base))
    appointment = text(tagged(home, "appointment")).rstrip(".")
    role = re.sub(r"^I am (currently )?(an? )?", "", appointment)
    role = role[:1].upper() + role[1:]
    subtitle = re.split(r"\s+at\s+|, ", role, maxsplit=1)[0]
    result = [command("cvheading", tex(name), tex(subtitle), r"\dotsep ".join(contacts))]
    interests = text(tagged(home, "interests")).rstrip(".")
    if interests:
        subject = re.sub(r"^My research interests (?:lie in|include) (?:the )?", "", interests)
        result.append(section("Research Interests", [tex(subject[:1].upper() + subject[1:]) + r".\par"]))
    if role:
        result.append(section("Academic Appointment", [tex(role) + r".\par"]))
    phd = tagged(home, "phd")
    if phd is None:
        raise ValueError("About Me is missing the data-cv=phd paragraph")
    institution = text(tagged(phd, "institution"))
    year = text(tagged(phd, "year"))
    if not institution:
        raise ValueError("Missing PhD institution in About Me")
    degrees = []
    for thesis in research_lists.get("theses", []):
        kind = field(thesis, "list-date").lower()
        if "phd" in kind:
            degree, where, ref = "PhD", ", ".join(filter(None, [institution, year])), "Thesis"
        elif "master" in kind:
            degree, where, ref = "Master’s degree", thesis.get("data-cv-institution", ""), "Thesis slides"
        else:
            continue
        details = by_class(thesis, "list-details")
        info = [tex(where) + "."] if where else []
        if details:
            advisor = flat(" ".join(details[0].xpath("./text()")))
            if advisor:
                prefix = "Advisers: " if " and " in advisor else "Adviser: "
                info.append(command("detail", tex(re.sub(r"^Supervised by ", prefix, advisor))))
            urls = details[0].xpath(".//a/@href")
            if urls:
                info.append(link(urls[0], "[" + ref + "]", base))
        degrees.append(command("degree", tex(degree), " ".join(info)))
    result.append(section("Education", degrees))
    return "\n".join(result)


def research_section(research, groups, base):
    journals, preprints = [], []
    for card in by_class(research, "paper-card"):
        title = command("textbf", tex(field(card, "paper-title")))
        # Only consider the paper's status links, not cross-references in a revision note.
        status_links = [a for a in by_class(card, "paper-status") if a.tag == "a"]
        journal = next((a for a in status_links if a.get("data-cv-citation") or
                        urlsplit(a.get("href", "")).hostname in {"doi.org", "dx.doi.org"}), None)
        content = [link(journal.get("href"), title, base) + "." if journal is not None else title + "."]
        authors = field(card, "paper-authors")
        if authors:
            content.append(tex(authors.rstrip(".")) + ".")
        if journal is not None:
            citation = journal.get("data-cv-citation", "")
            content.append(command("emph", tex(text(journal))) + (" " + tex(citation) if citation else "") + ".")
        for a in status_links:
            if a is journal:
                continue
            label = text(a)
            identifier = re.fullmatch(r"arXiv:(\d{2})\d{2}\.\d+(v\d+)?", label, re.I)
            year = f" (20{identifier[1]})" if identifier and journal is None else ""
            content.append(link(a.get("href"), tex(label), base) + year + ".")
        for badge in by_class(card, "paper-status"):
            if badge.tag == "span":
                content.append(tex(text(badge).rstrip(".")) + ".")
        for note in card.xpath(".//details[contains(@class,'revision-note')]/p"):
            # An initial bold month/year and subsequent generalisation are ancillary to the CV.
            prose = flat(" ".join(note.xpath("./text()")))
            sentence = re.split(r"(?<=\.)\s+", prose, maxsplit=1)[0]
            if sentence:
                content.append(tex(sentence))
        target = journals if journal is not None else preprints
        target.append(command("paperentry", " ".join(content)))
    projects = []
    for li in groups.get("current projects", []):
        title = command("textbf", tex(field(li, "list-header"))) + "."
        credit = field(li, "list-details").rstrip(".")
        projects.append(command("paperentry", title + (" " + tex(credit) + "." if credit else "")))
    parts = [section("Journal Articles", journals), section("Preprints", preprints),
             section("Work in Preparation", projects)]
    return "\n".join(parts)


def teaching_section(page, groups, base):
    roles = []
    for table in page.xpath("//main//table"):
        head = table.xpath("preceding-sibling::h3[1]")
        if not head:
            continue
        role = re.sub(r"^(.+) \(([^()]+)\)$", r"\1, \2", text(head[0]))
        roles.append(command("textbf", tex(role)) + r"\par")
        cols = [text(cell) for cell in table.xpath("./thead/tr/th")]
        rows = table.xpath("./tbody/tr")
        if len(rows) == 1 and len(cols) == 2:
            roles.append(", ".join(tex(text(cell)) for cell in rows[0].findall("./td")) + r".\par")
            continue
        roles.append(r"{\setlength{\tabcolsep}{0pt}\begin{tabularx}{\linewidth}{@{}X" +
                     r"@{\hspace{1em}}l" * (len(cols) - 1) + r"@{}}")
        roles.append(" & ".join(r"{\small " + tex(c) + "}" for c in cols) + r"\\\midrule")
        for tr in rows:
            cells = []
            for cell in tr.findall("./td"):
                for br in cell.findall(".//br"):
                    br.tail = ", " + (br.tail or "")
                val = text(cell)
                val = re.sub(r"(\d{4}) Semester (\d)(?: & (\d))?",
                             lambda m: m[1] + " S" + m[2] + (", S" + m[3] if m[3] else ""), val)
                if cell.get("data-label") == "Code":
                    val = val.upper()
                cells.append(tex(val))
            if len(cells) != len(cols):
                raise ValueError("Teaching table columns do not match header")
            roles.append(" & ".join(cells) + r"\\")
        roles.append(r"\end{tabularx}}\par\smallskip")
    service = [rich(x, base) + r"\par" for x in groups.get("academic service", [])]
    return section("Teaching", roles) + "\n" + section("Academic Service", service)


def activity_sections(page, base):
    groups = lists(page)
    talks, visits = [], []
    meeting_dates = set()
    for item in groups.get("seminars & talks", []):
        when = field(item, "list-date")
        short = when
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                parsed = datetime.strptime(when, fmt)
            except ValueError:
                continue
            short = f"{parsed.day} {parsed:%b %Y}"
            meeting_dates.update((url, parsed.strftime("%b %Y")) for url in item.xpath(".//a/@href"))
            break
        details = by_class(item, "list-details")
        venue = ""
        if details:
            # Handouts remain on the talk page. Keep event and seminar links in the CV.
            for a in details[0].xpath(".//a"):
                if re.fullmatch(r"(?:Slides|Notes)(?: \d+)?", text(a), re.I):
                    a.drop_tree()
            venue = rich(details[0], base)
            website = next((a for a in details[0].xpath(".//a") if text(a) == "Website"), None)
            if website is not None:
                label = re.sub(r"\s+([,.])", r"\1", flat(text(details[0]).replace("Website", ""))).strip(",. ")
                if label:
                    venue = link(website.get("href"), tex(label), base)
        talks.append(command("talk", tex(short), tex(field(item, "list-header")), venue.rstrip(".") + "." if venue else ""))
    for item in groups.get("visits & conferences", []):
        when = field(item, "list-date")
        date_key = re.sub(r"^(\w{3})[a-z]+ ", r"\1 ", when)
        detail_nodes = by_class(item, "list-details")
        role = text(detail_nodes[0]) if detail_nodes else ""
        if ("participant" in role.lower() or "speaker" in role.lower()) and "visitor" not in role.lower():
            if any((url, date_key) in meeting_dates for url in item.xpath(".//a/@href")):
                continue
        institution, separator, location = field(item, "list-header").partition(" (")
        title = command("textbf", tex(institution)) + (" (" + tex(location) if separator else "")
        detail = rich(detail_nodes[0], base) if detail_nodes else ""
        description = title + (" — " + detail if detail else "")
        when = re.sub(r"\b(January|February|March|April|June|July|August|September|October|November|December)\b",
                      lambda m: m[1][:3], when)
        visits.append(command("rowentry", tex(re.sub(r"\s*–\s*", "–", when)), description))
    return section("Talks and Seminars", talks), section("Visits and Conferences", visits)


def build(root, as_of):
    home, research, talks, teaching = [page_at(root, name + ".html") for name in
                                       ("index", "research", "talks", "teaching")]
    base = home.xpath('//link[@rel="canonical"]/@href')[0]
    groups = lists(research)
    talk_part, visit_part = activity_sections(talks, base)
    values = {"PROFILE": profile(home, research, groups, base),
              "RESEARCH": research_section(research, groups, base),
              "TEACHING": teaching_section(teaching, groups, base), "TALKS": talk_part,
              "VISITS": visit_part, "DATE": f"{as_of.day} {as_of:%B %Y}"}
    template = (HERE / "template.tex").read_text(encoding="utf-8")
    return re.sub(r"%%([A-Z]+)%%", lambda m: values[m[1]], template)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE.parent)
    parser.add_argument("--output", type=Path, default=Path("Tao-Qin-CV.tex"))
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    args.output.write_text(build(args.root, args.as_of), encoding="utf-8")
