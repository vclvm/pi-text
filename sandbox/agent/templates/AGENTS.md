# Project rules
<!-- Facts about this project the model would otherwise go looking for. Sent with every request:
     keep it short and concrete. Lines inside these comment marks are not sent. -->

## Build and tests
<!-- e.g. Java 21; one test: mvn -B -o -q test -Dtest=OrderControllerTest; all: mvn -B -o verify -->

## Conventions
<!-- e.g. controller tests: @WebMvcTest + @MockitoBean, like src/test/java/.../OrderControllerTest.java;
     no database in unit and controller tests; AssertJ; layers: controller → service → repository -->

## Don't
<!-- e.g. don't change the public API of module api-contracts; don't add dependencies -->

## Check
<!-- Commands that decide whether the agent's work passes: before a run that changed files ends,
     they run in the project's root, one per line, until one fails; a failure goes back to the
     agent (at most twice). $MODULES: the folders of the build files nearest to the changed files
     (comma-separated, "." for the root), $CHANGED_FILES: the changed files. e.g.
     mvn -B -q -o -pl "$MODULES" -am test
     Without commands here there is no check. -->
