const attendanceFilter = document.querySelector(".attendance-filter");

attendanceFilter?.querySelectorAll('[name="attendance_date"], [name="period"]').forEach((input) => {
    input.addEventListener("change", () => {
        if (attendanceFilter.reportValidity()) {
            attendanceFilter.requestSubmit();
        }
    });
});

document.querySelectorAll("[data-mark-all]").forEach((button) => {
    button.addEventListener("click", () => {
        const status = button.dataset.markAll;
        document.querySelectorAll(`[data-attendance-status="${status}"]`).forEach((input) => {
            input.checked = true;
        });
    });
});