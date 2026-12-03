const form = document.querySelector("#vehicle-form");
const lookup = document.querySelector("#lookup-vin");
const result = document.querySelector("#lookup-result");
const vinInput = form.elements.vin;
const detailFields = ["make", "model", "model_year"];
const autofilledFields = new Set();
let populatedVin;
let activeLookup;

function normalizedVin() {
  return vinInput.value.trim().toUpperCase();
}

vinInput.addEventListener("input", () => {
  const vin = normalizedVin();
  const populatedVinChanged = populatedVin && populatedVin !== vin;
  if (populatedVinChanged) {
    for (const field of autofilledFields) {
      field.value = "";
    }
    autofilledFields.clear();
    populatedVin = undefined;
  }
  if (populatedVinChanged || (activeLookup && activeLookup.vin !== vin)) {
    activeLookup?.controller.abort();
    result.textContent = "The VIN changed. Look it up again or enter vehicle details manually.";
  }
});

for (const name of detailFields) {
  const field = form.elements[name];
  field.addEventListener("input", () => {
    autofilledFields.delete(field);
    if (activeLookup && !activeLookup.controller.signal.aborted) {
      activeLookup.controller.abort();
      result.textContent = "Vehicle details changed during lookup. Your edits were kept.";
    }
  });
}

function showLookupError(details) {
  for (const [name, label] of [["vin", "VIN"], ["model_year", "Model year"]]) {
    const fieldError = details.fields?.[name]?.[0];
    if (fieldError) {
      result.textContent = `${label}. ${fieldError}`;
      form.elements[name].focus();
      return;
    }
  }
  result.textContent = details.message || "Lookup failed. Enter the details manually.";
}

lookup.addEventListener("click", async () => {
  const vin = normalizedVin();
  if (!/^[A-HJ-NPR-Z0-9]{17}$/.test(vin)) {
    result.textContent = "Enter a valid 17-character VIN first.";
    vinInput.focus();
    return;
  }

  const query = new URLSearchParams({ vin });
  if (form.elements.model_year.value) {
    query.set("model_year", form.elements.model_year.value);
  }
  const controller = new AbortController();
  activeLookup = { vin, controller };
  lookup.disabled = true;
  result.textContent = "Looking up vehicle details…";

  try {
    const response = await fetch(`/api/vin-lookup/?${query}`, {
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    const details = await response.json();
    if (controller.signal.aborted) {
      return;
    }
    if (normalizedVin() !== vin) {
      result.textContent = "The VIN changed during lookup. Look it up again to use the new value.";
      return;
    }
    if (!response.ok) {
      showLookupError(details);
      return;
    }
    for (const name of detailFields) {
      const field = form.elements[name];
      field.value = details[name];
      autofilledFields.add(field);
    }
    populatedVin = vin;
    result.textContent = "Details found. Review them before saving.";
  } catch {
    if (!controller.signal.aborted) {
      result.textContent = "Lookup failed. Enter the details manually.";
    }
  } finally {
    activeLookup = undefined;
    lookup.disabled = false;
  }
});
