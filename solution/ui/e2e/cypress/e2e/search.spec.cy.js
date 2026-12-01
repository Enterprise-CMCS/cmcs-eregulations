const TITLE_42 = 42;
const TITLE_45 = 45;

const SEARCH_TERM = "FMAP";
const SEARCH_TERM_2 = "almond";
const NO_RESULTS_SEARCH_TERM = "no results";
const SPACED_SEARCH_TERM = "test query";

describe("Search flow", { scrollBehavior: "center" }, () => {
    beforeEach(() => {
        cy.env(["DEPLOYING"]).then(({ DEPLOYING }) => {
            cy.intercept("/**", (req) => {
                req.headers["x-automated-test"] = DEPLOYING;
            });

            cy.intercept("**/v3/titles", [TITLE_42, TITLE_45]).as("titles");

            cy.intercept("POST", `**/v3/content-search**`, {
                fixture: "policy-docs-search.json",
            }).as("subjectFiles");

            cy.intercept(`**/v3/title/${TITLE_42}/parts`, {
                fixture: "parts-42.json",
            }).as("parts42");

            cy.intercept(`**/v3/title/${TITLE_45}/parts`, {
                fixture: "parts-45.json",
            }).as("parts45");

            cy.intercept("**/v3/resources/subjects**", {
                fixture: "subjects.json",
            }).as("subjects");

            cy.intercept("**/v3/resources/internal/categories**", {
                fixture: "categories-internal.json",
            }).as("internalCategories");

            cy.intercept("**/v3/resources/public/categories**", {
                fixture: "categories.json",
            }).as("categories");

            cy.intercept(`**/v3/content-search/counts**`, {
                fixture: "counts.json",
            }).as("counts");
        });
    });

    it("has a working search box on the homepage on desktop", () => {
        cy.clearIndexedDB();
        cy.viewport("macbook-15");
        cy.visit("/");
        cy.get(".header--search > form > input")
            .should("be.visible")
            .should("have.attr", "placeholder", "Search")
            .type(`${SEARCH_TERM}`);
        cy.get(".header--search > form").submit();

        cy.url().should("include", `/search/?q=${SEARCH_TERM}`);
    });

    it("has a working search box on the desktop on mobile when search open icon is clicked", () => {
        cy.viewport("iphone-x");
        cy.visit("/42/430/");
        cy.get("button.form__button--toggle-mobile-search")
            .should("be.visible")
            .click({ force: true });
        cy.get(".header--search > form > input")
            .should("be.visible")
            .type(`${SEARCH_TERM}`);

        cy.get(".header--search > form").submit();

        cy.url().should("include", `/search/?q=${SEARCH_TERM}`);
    });

    it("checks a11y for search page", () => {
        cy.viewport("macbook-15");
        cy.visit("/search/?q=FMAP", { timeout: 60000 });
        cy.checkLinkRel();
        cy.injectAxe();
        cy.checkAccessibility();
    });

    it("should have a working searchbox", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search`, { timeout: 60000 });
        cy.get("textarea#main-content")
            .should("exist")
            .type("test search", { force: true });
        cy.get('[data-testid="search-form-submit"]').click({
            force: true,
        });
        cy.url().should("include", "/search?q=test+search");
    });

    it("should be able to clear the searchbox", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.url().should("include", `/search/?q=${SEARCH_TERM}`);

        cy.get('[data-testid="clear-search-form"]').click({
            force: true,
        });

        cy.get("textarea#main-content")
            .should("exist")
            .type("test", { force: true });

        cy.get("textarea#main-content")
            .should("be.visible")
            .should("have.value", "test");

        cy.get('[data-testid="search-form-submit"]').click({
            force: true,
        });

        cy.url().should("include", "/search?q=test");

        cy.get('[data-testid="clear-search-form"]').click({
            force: true,
        });

        cy.get("textarea#main-content").should("have.value", "");

        cy.get('[data-testid="search-form-submit"]').click({
            force: true,
        });

        cy.url().should("not.include", "test");
    });

    it("shows the sign in Call to Action when there are search results", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });
        cy.get(".doc__list > .login-cta__div--search-no-results").should(
            "not.exist",
        );
        cy.get(
            ".search-results-count .login-cta__div--search-results",
        ).contains(
            "To see internal documents, sign in or learn how to get account access.",
        );
        cy.get("span[data-testid=loginSearchResults] a")
            .should("have.attr", "href")
            .and("include", "/login/?next=")
            .and("include", `${encodeURI(SEARCH_TERM)}`);
        cy.get("a.access__anchor")
            .should("have.attr", "href")
            .and("include", "/get-account-access/");

        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });
            cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });
            cy.get(".search-results-count .login-cta__div--search-results").should(
                "not.exist",
            );
        });
    });

    it("shows the sign in Call to Action when there are no search results", () => {
        cy.intercept(`**/v3/content-search/**`, {
            next: null,
            previous: null,
            count: 0,
            results: [],
        }).as("noResults");

        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${NO_RESULTS_SEARCH_TERM}`, { timeout: 60000 });

        cy.get(".search-results-count .login-cta__div--search-results").should(
            "not.exist",
        );
        cy.get(".doc__list .login-cta__div--search-no-results").contains(
            "To see internal documents, sign in or learn how to get account access.",
        );
        cy.get("span[data-testid=loginSearchNoResults] a")
            .should("have.attr", "href")
            .and("include", "/login/?next=")
            .and("include", `${encodeURI(NO_RESULTS_SEARCH_TERM)}`);
        cy.get("a.access__anchor")
            .should("have.attr", "href")
            .and("include", "/get-account-access/");

        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });
            cy.visit(`/search/?q=${NO_RESULTS_SEARCH_TERM}`, { timeout: 60000 });
            cy.get(".doc__list .login-cta__div--search-no-results").should(
                "not.exist",
            );
        });
    });

    it("should have the correct labels for public, regulations, and internal documents", () => {
        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.checkPolicyDocs({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });
        });
    });

    it("should go to the Subjects page with a selected subject when a subject chip is clicked", () => {
        cy.viewport("macbook-15");

        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });

            cy.get("textarea#main-content")
                .should("exist")
                .type(`${SEARCH_TERM_2}`, { force: true });
            cy.get('[data-testid="search-form-submit"]').click({
                force: true,
            });

            cy.get(`a[data-testid=add-subject-chip-9]`).first().click({
                force: true,
            });

            cy.url().should("include", "/subjects/?subjects=9");
            cy.get(".subject__heading")
                .should("exist")
                .and("have.text", "Care Coordination");
        });
    });

    it("should not show internal checkbox when not logged in", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });
        cy.get(".doc-type__toggle fieldset > div")
            .eq(0)
            .find("label")
            .should("have.text", "Regulations(3)");
        cy.get(".doc-type__toggle fieldset > div")
            .eq(1)
            .find("label")
            .should("have.text", "Public Resources(2)");
        cy.get(".doc-type__toggle fieldset > div").eq(2).should("not.exist");

        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });

            cy.get("textarea#main-content")
                .should("exist")
                .type(`${SEARCH_TERM}`, { force: true });
            cy.get('[data-testid="search-form-submit"]').click({
                force: true,
            });

            cy.get(".doc-type__toggle fieldset > div")
                .eq(2)
                .find("label")
                .should("have.text", "Internal Resources(1)");
        });
    });

    it("should not show the categories or subjects dropdowns when only regulations are selected", () => {
        cy.viewport("macbook-15");

        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });

            cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });
            cy.get("div[data-testid='category-select']").should("be.visible");
            cy.get("button[data-testid='subjects-activator']").should("be.visible");
            cy.get(".doc-type__toggle fieldset > div")
                .eq(0)
                .find("input")
                .check({ force: true });
            cy.get("div[data-testid='category-select']").should("not.be.visible");
            cy.get("button[data-testid='subjects-activator']").should(
                "not.be.visible",
            );
            cy.get(".doc-type__toggle fieldset > div");
            cy.get(".doc-type__toggle fieldset > div")
                .eq(1)
                .find("input")
                .check({ force: true });
            cy.get("div[data-testid='category-select']").should("be.visible");
            cy.get("button[data-testid='subjects-activator']").should("be.visible");
        });
    });

    it("has the correct type params in URL for each doc type combination", () => {
        cy.viewport("macbook-15");

        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });

            cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

            cy.get(".doc-type__toggle fieldset > div")
                .eq(0)
                .find("input")
                .check({ force: true });

            cy.url().should("include", `/search?q=${SEARCH_TERM}&type=regulations`);
            cy.url().should("not.include", "external");
            cy.url().should("not.include", "internal");

            cy.get(".doc-type__toggle fieldset > div")
                .eq(1)
                .find("input")
                .check({ force: true });

            cy.url().should(
                "include",
                `/search?q=${SEARCH_TERM}&type=regulations,external`,
            );
            cy.url().should("not.include", "internal");

            cy.get(".doc-type__toggle fieldset > div")
                .eq(2)
                .find("input")
                .check({ force: true });

            cy.url().should(
                "include",
                `/search?q=${SEARCH_TERM}&type=regulations,external,internal`,
            );
        });
    });

    it("category should be selected on load if included in URL", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search?q={SEARCH_TERM}&categories=3`);
        cy.get("div[data-testid='category-select']")
            .should("exist")
            .find(".v-select__selection")
            .should("have.text", "Related Regulations Fixture Item");
    });

    it("subject should be selected on load if included in the URL", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search?q={SEARCH_TERM}&subjects=2`);
        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "ABP")
            .click({ force: true });

        cy.get("button[data-testid=add-subject-2]").should(
            "have.class",
            "subjects-li__button--selected",
        );
    });

    it("subject should change in URL if new subject is selected from the Subjects dropdown", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search?q=${SEARCH_TERM}&subjects=2`);

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "ABP")
            .click({ force: true });

        cy.get("button[data-testid=add-subject-3]")
            .should("not.have.class", "subjects-li__button--selected")
            .find(".count:not(:hidden)")
            .should("have.text", "(15)");

        cy.get("button[data-testid=add-subject-3]").click({ force: true });

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "Access to Services")
            .click({ force: true });

        cy.get("button[data-testid=add-subject-2]").should(
            "not.have.class",
            "subjects-li__button--selected",
        );

        cy.get("button[data-testid=add-subject-3]").should(
            "have.class",
            "subjects-li__button--selected",
        );

        cy.url().should("include", "subjects=3");
    });

    it("subjects and categories can be selected simultaneously", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search?q=${SEARCH_TERM}`);

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .click();

        cy.get("button[data-testid=add-subject-3]").click({ force: true });

        cy.url().should("include", "subjects=3");

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "Access to Services");

        cy.get("div[data-testid='category-select']")
            .should("not.have.class", "v-input--disabled")
            .click();
        cy.get("div[data-testid='external-0']").click({ force: true });

        cy.get("div[data-testid='category-select']")
            .find(".v-select__selection")
            .should("have.text", "Related Statutes in Fixture");

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "Access to Services");

        cy.url().should("include", "subjects=3").and("include", "categories=1");
    });

    it("subjects can be cleared by clicking the clear button", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search?q=${SEARCH_TERM}`);

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .click();

        cy.get("button[data-testid=add-subject-3]").click({ force: true });

        cy.url().should("include", "subjects=3");

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "Access to Services")
            .click({ force: true });

        cy.get("i[data-testid='subjects-select-clear']").click({ force: true });

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .find(".subjects-select__label")
            .should("have.text", "Choose Subject");

        cy.url().should("not.include", "subjects=3");
    });

    it("should not clear selected filters when updating the search term", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search?q=${SEARCH_TERM}`);

        // Select subject
        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .click();
        cy.get("button[data-testid=add-subject-3]").click({ force: true });
        cy.url().should("include", "subjects=3");

        // Select category
        cy.get("div[data-testid='category-select']").click();
        cy.get("div[data-testid='external-0']").click({ force: true });
        cy.url().should("include", "subjects=3")
            .and("include", "categories=1");

        // Update search term
        cy.get("textarea#main-content")
            .clear();
        cy.get("textarea#main-content")
            .type("new search term");
        cy.get('[data-testid="search-form-submit"]').click({
            force: true,
        });

        // Assert that the selected filters are still in the URL
        cy.url().should("include", "subjects=3")
            .and("include", "categories=1")
            .and("include", "q=new+search+term");
    });

    it("displays results of the search and highlights search term in regulation text", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });
        cy.get("a.document__link--regulations")
            .first()
            .should("have.attr", "href")
            .and("include", `${SEARCH_TERM}#435-928`);
        cy.get("a.document__link--regulations")
            .first()
            .click({ force: true });
        cy.url().should("include", `${SEARCH_TERM}#435-928`);
        cy.focused().then(($el) => {
            cy.get($el).within((_$focusedEl) => {
                cy.get("mark.highlight")
                    .contains(`${SEARCH_TERM}`)
                    .should(
                        "have.css",
                        "background-color",
                        "rgb(252, 229, 175)",
                    );
            });
        });
    });

    it("shows the appropriate messages when there are no search results", () => {
        cy.intercept(`**/v3/content-search/**`, {
            next: null,
            previous: null,
            count: 0,
            results: [],
        }).as("noResults");

        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${NO_RESULTS_SEARCH_TERM}`, { timeout: 60000 });

        cy.get(".no-results__span").should(
            "have.text",
            `Your search for ${NO_RESULTS_SEARCH_TERM} did not match any results on eRegulations.`,
        );

        cy.get("[data-testid=research-row-1]").should("not.exist");

        cy.get(".doc-type__toggle fieldset > div")
            .eq(1)
            .find("input")
            .check({ force: true });

        cy.get(".no-results__span").should(
            "have.text",
            `Your search for ${NO_RESULTS_SEARCH_TERM} did not match any results with the selected filters.`,
        );

        cy.get("[data-testid=research-row-1]")
            .should("exist")
            .find("[data-testid=reset-filters-parent] a")
            .should("have.text", " reset all active filters")
            .click({ force: true });

        cy.get(".no-results__span").should(
            "have.text",
            `Your search for ${NO_RESULTS_SEARCH_TERM} did not match any results on eRegulations.`,
        );

        cy.get("[data-testid=research-row-1]").should("not.exist");

        cy.get(".doc-type__toggle fieldset > div")
            .eq(1)
            .find("input")
            .should("not.be.checked");
    });

    it("has a Continue Your Research section on the search page", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });
        cy.get(".more-info__title").should("exist");
        cy.get(".more-info__title").should(
            "have.text",
            " Continue Your Research ",
        );

        cy.get("[data-testid=research-row-1]").should("not.exist");
        cy.get("[data-testid=research-row-2]").should("exist");
    });

    it("properly quotes searches and updates the Continue Your Research component when quoted", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SPACED_SEARCH_TERM}`, { timeout: 60000 });
        cy.get(".more-info__title").should("exist");
        cy.get(".more-info__title").should(
            "have.text",
            " Continue Your Research ",
        );

        cy.get("[data-testid=research-row-1]")
            .should("exist")
            .find("[data-testid=quoted-search-link-parent] a")
            .should("exist")
            .and("have.text", '"test query"')
            .click({ force: true });

        cy.url().should("include", "/search?q=%22test+query%22");

        cy.get("[data-testid=research-row-1]").should("not.exist");
    });

    it("should show the correct URL parameters when sorting", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.get("div[data-testid='sort-select']")
            .find(".v-select__selection")
            .should("have.text", "Relevance");

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-newest']").click({ force: true });

        cy.get("div[data-testid='sort-select']")
            .find(".v-select__selection")
            .should("have.text", "Newest");
        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date`,
        );

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-oldest']").click({ force: true });

        cy.get("div[data-testid='sort-select']")
            .find(".v-select__selection")
            .should("have.text", "Oldest");
        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=date`,
        );

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-relevance']").click({ force: true });

        cy.get("div[data-testid='sort-select']")
            .find(".v-select__selection")
            .should("have.text", "Relevance");
        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}`,
        );
    });

    it("should disable newest and oldest sort options when only Regulations are selected", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.get(".doc-type__toggle fieldset > div")
            .eq(0)
            .find("input")
            .check({ force: true });

        cy.get("div[data-testid='sort-select']").click();

        cy.get("div[data-testid='sort-newest']").should("have.class", "v-list-item--disabled");
        cy.get("div[data-testid='sort-oldest']").should("have.class", "v-list-item--disabled");

        cy.get("div[data-testid='sort-newest']").click({ force: true });
        cy.url().should(
            "not.include",
            `&sort=-date`,
        );

        cy.get("div[data-testid='sort-oldest']").click({ force: true });
        cy.url().should(
            "not.include",
            `&sort=date`,
        );

        cy.get(".doc-type__toggle fieldset > div")
            .eq(0)
            .find("input")
            .uncheck({ force: true });

        cy.get("div[data-testid='sort-select']").click();

        cy.get("div[data-testid='sort-newest']").should("not.have.class", "v-list-item--disabled");
        cy.get("div[data-testid='sort-oldest']").should("not.have.class", "v-list-item--disabled");

        cy.get("div[data-testid='sort-oldest']").click({ force: true });
        cy.url().should(
            "include",
            `&sort=date`,
        );
    });

    it("should not show sort dropdown if there are no results", () => {
        cy.intercept("POST", `**/v3/content-search**`, {
            next: null,
            previous: null,
            count: 0,
            results: [],
        }).as("noResults");

        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${NO_RESULTS_SEARCH_TERM}`, { timeout: 60000 });

        cy.get("div[data-testid='sort-select']").should("not.exist");
    });

    it("should keep sort selection if public resources are selected", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-newest']").click({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date`,
        );

        cy.get(".doc-type__toggle fieldset > div")
            .eq(1)
            .find("input")
            .check({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date&type=external`,
        );
    });

    it("should keep sort selection if internal resources are selected", () => {
        cy.viewport("macbook-15");
        cy.env(["TEST_USERNAME", "TEST_PASSWORD"]).then(({ TEST_USERNAME, TEST_PASSWORD }) => {
            cy.eregsLogin({
                username: TEST_USERNAME,
                password: TEST_PASSWORD,
                landingPage: "/search/",
            });

            cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

            cy.get("div[data-testid='sort-select']").click();
            cy.get("div[data-testid='sort-newest']").click({ force: true });

            cy.url().should(
                "include",
                `/search?q=${SEARCH_TERM}&sort=-date`,
            );

            cy.get(".doc-type__toggle fieldset > div")
                .eq(2)
                .find("input")
                .check({ force: true });

            cy.url().should(
                "include",
                `/search?q=${SEARCH_TERM}&sort=-date&type=internal`,
            );
        });
    });

    it("should keep sort selection if new search term is entered", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-newest']").click({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date`,
        );

        cy.get("textarea#main-content")
            .clear({ force: true });
        cy.get("textarea#main-content")
            .type("new search term", { force: true });
        cy.get('[data-testid="search-form-submit"]').click({
            force: true,
        });

        cy.url().should(
            "include",
            `/search?sort=-date&q=new+search+term`,
        );
    });

    it("should keep sort selection if subject is selected", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-newest']").click({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date`,
        );

        cy.get("button[data-testid='subjects-activator']")
            .should("exist")
            .click();

        cy.get("button[data-testid=add-subject-3]").click({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date&subjects=3`,
        );
    });

    it("should keep sort selection if category is selected", () => {
        cy.viewport("macbook-15");
        cy.visit(`/search/?q=${SEARCH_TERM}`, { timeout: 60000 });

        cy.get("div[data-testid='sort-select']").click();
        cy.get("div[data-testid='sort-newest']").click({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date`,
        );

        cy.scrollTo("top");
        cy.get("div[data-testid='category-select']")
            .should("not.have.class", "v-input--disabled")
            .click();
        cy.get("div[data-testid='external-0']").click({ force: true });

        cy.url().should(
            "include",
            `/search?q=${SEARCH_TERM}&sort=-date&categories=1`,
        );
    });
});
