import { describe, it, expect } from "vitest";
import { mount } from "@vue/test-utils";
import { createVuetify } from "vuetify";
import * as components from "vuetify/components";
import * as directives from "vuetify/directives";

import IconCard from "./IconCard.vue";

const vuetify = createVuetify({
    components,
    directives,
});

describe("IconCard", () => {
    describe("renders the correct icon based on the icon prop", () => {
        it("renders the 'book' icon when iconType is 'book'", () => {
            const wrapper = mount(IconCard, {
                global: {
                    plugins: [vuetify],
                },
                props: {
                    iconType: "book",
                },
            });

            expect(wrapper.find('[data-testid="icon--book"]').exists()).toBe(true);
            expect(wrapper.html()).toMatchSnapshot();
        });

        it("renders the 'clipboard' icon when iconType is 'clipboard'", () => {
            const wrapper = mount(IconCard, {
                global: {
                    plugins: [vuetify],
                },
                props: {
                    iconType: "clipboard",
                },
            });

            expect(wrapper.find('[data-testid="icon--clipboard"]').exists()).toBe(true);
            expect(wrapper.html()).toMatchSnapshot();
        });

        it("renders the 'search' icon when iconType is 'search'", () => {
            const wrapper = mount(IconCard, {
                global: {
                    plugins: [vuetify],
                },
                props: {
                    iconType: "search",
                },
            });

            expect(wrapper.find('[data-testid="icon--search"]').exists()).toBe(true);
            expect(wrapper.html()).toMatchSnapshot();
        });
    });
});
