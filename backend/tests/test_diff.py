from app.services.diff_service import DiffService

DIFF = """diff --git a/db/schema.sql b/db/schema.sql
index 1..2 100644
--- a/db/schema.sql
+++ b/db/schema.sql
@@ -1,3 +1,3 @@
 create table x;
--- old comment
+-- new comment
 end;
@@ -10 +10 @@
-a
+b
diff --git a/app/auth.py b/app/auth.py
new file mode 100644
--- /dev/null
+++ b/app/auth.py
@@ -0,0 +1,2 @@
+def login():
+    pass
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1 +0,0 @@
-x = 1
diff --git a/a.txt b/b.txt
similarity index 100%
rename from a.txt
rename to b.txt
"""


def test_parse_diff_handles_edge_cases():
    files = {f["path"]: f for f in DiffService.parse_diff(DIFF)}
    schema = files["db/schema.sql"]
    # "--- old comment" is a removed line, not a file header; single-line hunk "@@ -10 +10 @@" is parsed
    assert len(schema["hunks"]) == 2
    assert schema["added_lines"] == [2, 10] and schema["removed_lines"] == [2, 10]
    assert files["app/auth.py"]["status"] == "added" and files["app/auth.py"]["added_lines"] == [1, 2]
    assert files["old.py"]["status"] == "deleted"
    assert files["b.txt"]["status"] == "renamed" and files["b.txt"]["old_path"] == "a.txt"


def test_architectural_impact():
    files = DiffService.parse_diff(DIFF)
    assert DiffService.get_architectural_impact(files) == ["app/auth.py"]
    assert "old.py" in DiffService.get_architectural_impact(files, {"old.py"})
