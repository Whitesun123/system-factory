# Using System Factory 2, step by step

System Factory takes a small Python problem, lets a model write the fix, lets two other models review it, runs every claim as a test, and then waits for you. It never merges, pushes or deploys anything.

## 1. Install what it needs

1. **Git** ([download](https://git-scm.com/downloads/win)). Always needed.
2. **Docker Desktop** ([download](https://docs.docker.com/desktop/setup/install/windows-install/)). The Windows app does not need it, but can use it as the stronger protection. From source it is needed as soon as real models write code: that code runs only inside a container. Start Docker before System Factory.
3. **System Factory**, in one of two ways:
   - **Windows app.** Download the installer or the portable zip from the [releases](https://github.com/Whitesun123/system-factory/releases). The files are not signed, so Windows may say "Windows protected your PC". Compare the file with `SHA256SUMS.txt` if you like, then choose More info, Run anyway. Or build the same app yourself: [desktop guide](DESKTOP.md#build).
   - **From source.** Python 3.11 or later and Node.js:

     ```powershell
     git clone -b v2-development https://github.com/Whitesun123/system-factory.git
     cd system-factory
     python -m pip install -r requirements.txt -c constraints.txt
     cd dashboard; npm ci; npm run build; cd ..
     python -m systemfactory serve --config models/system-factory.managed.json
     ```

     Then open http://127.0.0.1:8765/app/.
4. **The protection.** Code written by a model is always locked in while it is tested. In the app, File, Setup offers two ways:
   - **Built into Windows:** nothing to install. For your own projects and for models you chose yourself. It shares Windows with everything else, so a security hole in Windows could let code out.
   - **Docker:** stronger, a separate Linux system. For projects or models you do not trust. Docker Desktop must be running; press Build sandbox image once.

   The [desktop guide](DESKTOP.md#protection) compares them. From source it is always Docker: run `scripts/build_sandbox_image.ps1` once.

## 2. Try it without a model

1. Under **New conversation**, click a sample such as "Free shipping not applied for orders of exactly $50".
2. Leave **Simulated models** selected and click **Start workflow**.
3. Watch the steps: triage, plan, a test that fails first, the fix, tests, two reviews, the final check.
4. Read the change under **Your decision is needed**, enter your name, and choose Approve or Reject.

"Simulated" means a fixed program plays the models. It shows how the system works, not how good a model is. Some samples are meant to fail.

## 3. Connect real models

Choose one or mix both. You need one coder and two reviewers.

### Local models: free, nothing leaves your computer

1. Get [Basalt](https://github.com/jesdga95/basalt) 0.10.0 and an NVIDIA card with 16 GB of memory.
2. Download the three model files listed in [models/README.md](../../models/README.md) into one folder, together with `basalt_config.managed.json` from this repository.
3. Let System Factory know where both are:
   - **Windows app:** File, Setup. Choose `basalt.exe` (in Basalt's `bin` folder) and `basalt_config.managed.json`. Basalt then starts and stops together with the window. The right end of the menu bar says whether it runs; click it for details.
   - **From source:** start the server yourself and leave its window open:

     ```powershell
     basalt serve --config <folder>\basalt_config.managed.json
     ```
4. In System Factory, open **Models**. The three models appear, and System Factory loads and unloads them by itself, one at a time.

### Cloud models: paid, and your source code goes to the provider

1. Open **Configuration** and find Anthropic, OpenAI, Google Gemini or Mistral.
2. Paste your API key and save it. It goes into Windows Credential Manager. **Test key** costs nothing.
3. Tick **Use …**, agree to send source code, and set a limit for one workflow and for a month.
4. Choose the provider's models for the coder and the reviewers. Check the changes, then save. They apply to workflows started later.

Chat and evaluations use local models only. So far these connections were tested with scripted answers, not with a paid request. Begin with a low limit.

## 4. Fix a bug

1. Choose the **project**. Two small ones are included; your own is step 7.
2. Write a **title**, for example "Customers with exactly $50.00 are charged shipping".
3. In the **description**, say what happens and what should happen, and add an example that can be run. The example matters most: it becomes the test that must fail before the fix and pass after it.

   ````text
   Our policy is that orders of $50.00 or more ship free, but a customer whose order
   came to exactly $50.00 was charged the $4.99 fee at checkout. This is wrong.

   ```python
   >>> from shopcart.checkout import shipping_cost
   >>> shipping_cost(50.0)
   0.0
   ```
   ````
4. Choose **Configured models**, then **Start workflow**.

Tips: one problem for each workflow. State the rule, not only the example: reviewers check the change against what you wrote and against the project's README.

## 5. Add a feature

1. Tick **New feature** and choose **Configured models**.
2. Put examples of the new behaviour into the description, as in step 4. The models see these.
3. Put other examples of the same behaviour into the second field, **Checks that no agent sees**: one function call each, with other values. They decide at the end whether the solution is general or only fits your examples.

A feature must fit into files that exist already.

## 6. Decide

A finished workflow waits under **Your decision is needed**. Before you approve:

1. Read the **change** line by line. This is the step nobody else can do for you.
2. Look at the **findings** and at what their checks returned.
3. Ask whether something is missing that you never wrote down.

**Approving does not merge.** It records your decision. The change and its new test are on a branch named `sf/wf-<number>` in the project's repository in the data folder. For workflow 12 of the project `mine`, take both into your own repository like this:

```powershell
git -C "<data folder>\repos\mine" diff --output="$env:TEMP\change.patch" main sf/wf-12
cd C:\path\to\your\repository
git apply --check "$env:TEMP\change.patch"
git apply "$env:TEMP\change.patch"
```

If it says the patch does not apply and your files have Windows line endings, write `git -c core.autocrlf=true apply` instead of `git apply`. Then run your own tests and commit. `--check` changes nothing; it says whether the patch fits.

If a workflow is **blocked** or **failed**, it says why. Usual reasons: the example already passes, the example has a mistake, Docker was chosen and is not running, or the models did not find a solution. Correct the description and start again. A blocked workflow is a safe result: nothing wrong was offered to you.

## 7. Use your own project

System Factory works on a copy. Your folder is never changed.

**It must be** written in Python, need no packages beyond the standard library and pytest, and keep its code in the main folder or in packages there, not in a folder named `src`. Its tests must pass. A project without tests works too, but then nothing checks that the rest still works.

1. Below the task text, press **Add project** (or File, Add project).
2. Choose the folder. The window shows how many files would be copied, what is left out, and which files seem to hold a key or a password. Look at those before you go on. With cloud models, the provider receives code of this project.
3. Press **Add**. Its tests run once, locked in by the protection you chose. Then the project is selected.
4. Write what should be done and start, as in steps 4 and 5. A bug needs an example that can be run, with `>>>`. Without one the workflow stops and says so.

Left out: files that usually hold secrets, such as `.env` and private keys; whatever Git ignores there; links; other repositories inside; files over 5 MB. Your personal list of ignored files for all repositories is not used. The limits are 5,000 files and 200 MB.

- **After you changed your project**, choose it and press **Update**. New workflows use the new state; those already started keep the old one.
- **After you approved a change**, take it into your folder (step 6), run your tests, then press Update. The next workflow builds on it.
- **To remove it**, press Update, then Remove from the list. Your folder, the copy and its history stay.

From the source version, which uses Docker:

```powershell
python -m systemfactory add-project C:\path\to\your\project
python -m systemfactory remove-project your-project
```

The same `add-project` command updates it.

## 8. Everyday habits

- **Start:** System Factory; if you chose Docker, start Docker first. Without the Windows app, start the model server before it.
- **Before closing**, nothing is needed. A running workflow continues at the next start.
- **Look back:** the timeline and the replay show what each model did. **Evaluations** shows measured runs.
- **Keep the data folder.** It holds the database, the repositories and your settings.

## What to expect from the local models

Measured on 2026-12-24 with an RTX 5080 ([results](M7_RESULTS.md)):

- **Coding:** 6 of 9 small tasks solved, in about a minute each. For the other three nothing was offered. Nothing wrong was offered.
- **Reviewing:** of 20 looks at wrong patches, the two reviewers together caught 15 to 16 and approved 4. The four were always the same two cases: a wrong permission rule and a missing function.
- **Correct patches** were usually let through. One of ten was blocked in the second run, because a reviewer made up a rule.

The reviewers are a help, not a guarantee. Your own reading of the change is the last check, and the most important one.
