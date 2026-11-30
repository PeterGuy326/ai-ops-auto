"""HTML projection shared by reviewed text-and-cover article channels."""

from urllib.parse import urlsplit
from xml.etree import ElementTree

from ..core.enums import ContentType
from .base import AgentContractRendererUnavailable


def _body_html(body):
    import markdown
    return markdown.markdown(body, extensions=["fenced_code", "tables", "nl2br"])


def article_projection(content):
    if (content.content_type not in (ContentType.IMAGE_TEXT, ContentType.LONG_ARTICLE)
            or not content.title.strip() or not content.body.strip() or content.videos or content.tags
            or content.extra or len(content.images) > 1):
        raise AgentContractRendererUnavailable("送审支持文章正文和最多一张封面")
    html = _body_html(content.body)
    allowed = {"p", "br", "hr", "strong", "em", "a", "img", "ul", "ol", "li", "blockquote",
               "h1", "h2", "h3", "h4", "h5", "h6", "pre", "code", "table", "thead", "tbody",
               "tr", "th", "td"}
    try:
        elements = ElementTree.fromstring("<article>" + html + "</article>")
    except ElementTree.ParseError:
        raise AgentContractRendererUnavailable("正文含无法核对的 HTML") from None
    for node in list(elements.iter())[1:]:
        attrs = {"a": {"href", "title"}, "img": {"src", "title", "alt"}, "code": {"class"}}.get(node.tag, set())
        if node.tag not in allowed or node.attrib.keys() - attrs:
            raise AgentContractRendererUnavailable("正文含不支持的标签或属性")
        for key in ("href", "src"):
            if key in node.attrib and urlsplit(node.attrib[key]).scheme not in {"https", "http"}:
                raise AgentContractRendererUnavailable("正文链接或配图需要完整的 HTTP(S) 地址")
    return {"title": content.title, "body_html": html, "cover": bool(content.images)}
