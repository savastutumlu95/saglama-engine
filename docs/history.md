# Where this history comes from

saglama.com is built in one private repository, together with the PDF reader, the website and work that has nothing to do with this engine. On 23 December 2026 I took the engine's history out of it with [git filter-repo](https://github.com/newren/git-filter-repo).

**What is as it was.** The 134 commits up to 11 November 2026, their dates, their order, their branches and merges, their author, and the coding agent named in most of them. Each commit ends with `Source-Commit:`, the id of the private commit it came from. If you talk to me, I can open any of them on my screen.

**What was changed by script, in every version of every file.**

- Paths and the package name: `saglama/pipeline/saglama_pipeline` became `src/saglama_engine`. The tests got plainer file names.
- `ir/parse.py` is cut from the reader's file of the same name. In each commit the script kept the definitions that place a debt line, word for word, and dropped the rest. `engine/export.py` is cut the same way to one function.
- Tests that need the reader, the exporter or a company's PDF were dropped. The others are unchanged.
- Comments lost their references to private notes, and one bank's name was replaced in invented test rows.

**What was changed by hand.** The messages. The originals also tell about the website, the servers and people I wrote to, so I shortened 120 of the 134 to the part about these files. Fourteen are as they were.

**What this means for you.** An old commit may not run on its own, because the files around it are missing. The version you are looking at does, and the checks above the README run on it.

The commits of 23 December 2026 were made for this repository: packaging, the command line, the 16 companies and these pages.

## Since the first release

New work comes as ordinary commits. The same script cuts the files, and `Source-Commit:` names the state of the private repository they were taken from. What a version can do that the one before could not is in the [changelog](../CHANGELOG.md).

In `ir/talimat.py` the table of rules is the private file's own, word for word. The three functions below it are new and say that no instruction is here, because the instructions belong to the PDF reader. Only the publication gate asks them.

## The line that is not in this history

The refusal of 5 September 2026 was written inside the page loop of the reader, so its own diff is not here. This is the part that matters, as it stands in the private commit `59498dc0c1d0`:

```python
if spec is None and state.statement == "bilanco" and state.section in {"kv", "uv"} \
        and (re.match(r"^(?:diger )?finansal (?:borclanmalar|yukumlulukler)\b", cnorm)
             or (cnorm.startswith("kiralama ") and "borclar" in cnorm)):
    # RNPOL: a readable financial-liability caption outside
    # the supported dictionary is not evidence of absence.
    # Refuse instead of allowing the adapter to zero-fill it.
    ...
    if not (proven_nil or parent_covers):
        message = (f"page {idx + 1}: unmapped financial liability {caption!r} "
                   f"in {state.section}; statement refused, absence is not zero")
```

The October fix is in the history in full: `git log --grep "without a borrowing heading"`.
