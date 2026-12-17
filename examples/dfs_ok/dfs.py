"""模拟教学代码，供静态核查。"""

graph = {"A": ["B", "C"], "B": ["D", "E"], "C": ["E"], "D": [], "E": []}
visited = set()


def dfs(v):
    if v in visited:
        return
    visited.add(v)
    print(v, end=" ")
    for neighbor in graph[v]:
        dfs(neighbor)


dfs("A")
