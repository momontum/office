import re


def client_paths(source: str) -> set[str]:
    paths = set()
    for raw in re.findall(r"""['"`](/api/v1/[^'"`]+|/mcp)['"`]""", source):
        path = raw.partition("?")[0]
        path = re.sub(r"\$\{(?:query|qs|q)\}$", "", path)
        paths.add(re.sub(r"\$\{(?:cameraId|ticketId)\}", "{id}", path))
    return paths
