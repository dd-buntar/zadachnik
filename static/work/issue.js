const issueForm = document.querySelector("#issue-form");
if (issueForm) {
    const count = issueForm.querySelector("#selected-count");
    const photoSetting = issueForm.elements.namedItem("pages_required");
    const modes = issueForm.querySelectorAll("[data-photo-mode]");

    function updateSummary() {
        count.value = issueForm.querySelectorAll('input[name="student_ids"]:checked').length;
        for (const mode of modes) {
            mode.hidden = mode.dataset.photoMode !== photoSetting.value;
        }
    }

    issueForm.addEventListener("change", updateSummary);
    window.addEventListener("pageshow", updateSummary);
    updateSummary();
}
