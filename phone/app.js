const button = document.querySelector("#refresh");
const message = document.querySelector("#status");

button.addEventListener("click", async () => {
  button.disabled = true;
  message.textContent = "Checking company boards…";
  try {
    const response = await fetch("refresh", {
      method: "POST",
      headers: {"X-Job-Search": "refresh"},
    });
    if (!response.ok) throw new Error("Refresh request failed");
    while (true) {
      await new Promise(resolve => setTimeout(resolve, 2000));
      const response = await fetch("status");
      if (!response.ok) throw new Error("Status request failed");
      const {status} = await response.json();
      if (status === "done") {
        location.reload();
        return;
      }
      if (status !== "running") throw new Error("Search failed");
    }
  } catch {
    message.textContent = "Couldn’t refresh. Try again in a moment.";
    button.disabled = false;
  }
});
