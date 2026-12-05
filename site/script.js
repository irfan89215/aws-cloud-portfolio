// Fetch the counts from the API and show them in the footer.
fetch("https://47shfsv4xh.execute-api.ap-south-1.amazonaws.com/count")
  .then(function (r) { return r.json(); })
  .then(function (data) {
    document.getElementById("visitor-count").textContent = data.count;
    document.getElementById("unique-count").textContent = data.unique;
  })
  .catch(function () {
    document.getElementById("visitor-count").textContent = "unavailable";
    document.getElementById("unique-count").textContent = "unavailable";
  });
