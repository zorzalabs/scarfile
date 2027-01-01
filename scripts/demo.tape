# Record the demo from the README. Run it from the root of this repository:
#   uv run vhs scripts/demo.tape
Output assets/demo.gif

Set Shell "bash"
Set FontSize 14
Set Width 1100
Set Height 700
Set Padding 20
Set TypingSpeed 35ms

Hide
Type "./scripts/make_demo_repo.sh"
Enter
Sleep 1s
Type "cd /tmp/scarfile-demo && export PS1='$ ' && clear"
Enter
Sleep 500ms
Show

Type "# 1. Read the git history"
Enter
Sleep 400ms
Type "scarfile scan"
Enter
Sleep 3500ms

Hide
Type "clear"
Enter
Show
Type "# 2. See what broke in refresh_session before, and what to keep"
Enter
Sleep 300ms
Type "scarfile explain auth/session.py::refresh_session --diff --limit 1"
Enter
Sleep 7s

Hide
Type "clear"
Enter
Show
Type "# 3. Move the function down 15 lines, change it, and stage it"
Enter
Sleep 300ms
Type `python3 -c 'p="auth/session.py"; s=open(p).read(); open(p,"w").write("\n".join(f"# padding {i}" for i in range(1,16)) + "\n" + s.replace("return dict(record)", "return record"))'`
Enter
Sleep 800ms
Type "git add auth/session.py"
Enter
Sleep 500ms
Type "# 4. Check the change. The warnings moved along with the function"
Enter
Sleep 300ms
Type "scarfile check --staged"
Enter
Sleep 7s
