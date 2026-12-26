package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Booksv1 extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllBooksHappyPath() {
        Response response = get("/books/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getList("Books"));
    }

    @Test
    public void addNewBookHappyPath() {
        String payload = "{\"book_title\": \"New Book Title\", \"secret\": \"secretContent\"}";
        Response response = post("/books/v1", null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Book has been added.");
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void addNewBookWithExistingTitle() {
        String payload = "{\"book_title\": \"book99\", \"secret\": \"secretContent\"}";
        Response response = post("/books/v1", null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("message"), "Book Already exists!");
    }

    @Test
    public void addNewBookWithoutAuthorization() {
        String payload = "{\"book_title\": \"Unauthorized Book\", \"secret\": \"secretContent\"}";
        Response response = post("/books/v1", null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid token. Please log in again.");
    }

    @Test
    public void addNewBookWithMissingFields() {
        String payload = "{\"book_title\": \"\"}"; // Missing secret
        Response response = post("/books/v1", null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("message"), "Book Already exists!"); // Assuming this is the response for invalid request
    }

    @Test
    public void getAllBooksEmptyResponse() {
        // Assuming we can clear the database for this test
        Response clearResponse = get("/clearbooks", null, null, null);
        Assert.assertEquals(clearResponse.getStatusCode(), 200);

        Response response = get("/books/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("Books").isEmpty());
    }
}