// Personal sign-in, used only where the server asks for it. The public demo never shows this.
let me = null;  // the signed-in person: { login, name, admin }

// Resolves once the visitor may use the page: at once in the demo, else after signing in.
async function ensureSignedIn() {
  const { sign_in: needed, user } = await api("/api/session");
  me = user;
  if (needed && !user) await askToSignIn();
  document.body.classList.toggle("signed-in", !!me);
  document.body.classList.toggle("clerk-only", !!me && !me.admin);
  const who = $("#who");
  if (me && who) {
    who.hidden = false;
    who.querySelector("span").textContent = me.name;
    who.querySelector("button").onclick = async () => {
      await fetch("/api/session", { method: "DELETE" });
      location.reload();  // nothing of the last person stays on screen
    };
  }
}

function askToSignIn() {
  const page = document.createElement("div");
  page.className = "modal sign-in";
  page.innerHTML = `<form class="modal-card" aria-labelledby="si-title">
      <h2 id="si-title">Sign in to ClearLedger</h2>
      <p class="muted">Your name goes on every decision you make.</p>
      <label>Login<input name="login" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="64" required /></label>
      <label>Password<input name="password" type="password" autocomplete="current-password" maxlength="200" required /></label>
      <p class="up-error hidden" role="alert"></p>
      <button class="primary">Sign in</button>
    </form>`;
  document.body.append(page);
  const form = page.querySelector("form"), error = page.querySelector(".up-error"), button = page.querySelector("button");
  form.login.focus();
  return new Promise((done) => {
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      button.disabled = true;
      error.classList.add("hidden");
      try {
        me = (await api("/api/session", { login: form.login.value, password: form.password.value })).user;
        page.remove();
        done();
      } catch (err) {
        error.textContent = err.message;
        error.classList.remove("hidden");
        form.password.value = "";
        form.password.focus();
      } finally { button.disabled = false; }
    };
  });
}
