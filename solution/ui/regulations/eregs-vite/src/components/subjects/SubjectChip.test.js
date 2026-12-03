import { mount, RouterLinkStub } from "@vue/test-utils";
import { describe, it, expect } from "vitest";

import SubjectChip from "./SubjectChip.vue";

describe("Subject Chip", () => {
    it("Renders a Subject Chip", async () => {
        const wrapper = mount(SubjectChip, {
            global: {
                stubs: { RouterLink: RouterLinkStub },
            },
            props: {
                subjectName: "Subject Name",
                subjectId: 2,
                title: "View resources for Subject Name",
            },
        });

        expect(wrapper.html()).toMatchSnapshot();
    });
});
